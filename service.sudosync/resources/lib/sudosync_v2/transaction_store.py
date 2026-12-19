# -------------------------------------------------------------------------
# SudoSync for Kodi
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
# -------------------------------------------------------------------------
"""Durable shared backup and transaction-journal storage for SudoSync v2."""
from __future__ import absolute_import

import calendar
import copy
import logging
import re
import time
import uuid

from .schema import validate_snapshot
from .storage import RepositoryError, encode_json

logger = logging.getLogger(__name__)


JOURNAL_FORMAT = "SudoSync v2 transaction journal"
JOURNAL_SCHEMA_VERSION = 1
PROGRESS_FORMAT = "SudoSync v2 transaction journal progress"
# What changes in a journal after it was prepared: its state and, per item,
# the status keys (status, started_at, verified_at, superseded_*).
JOURNAL_STATE_KEYS = ("status", "error", "finished_at")
ITEM_PLAN_KEYS = ("type", "kodi_id", "identity", "before", "after", "changes", "target_versions")
FINISHED_STATUSES = ("committed", "aborted")

# A journal of at most this many items is rewritten as a whole after every
# step, as before 2.5.0. A larger one is rewritten only when its state changes;
# in between, each changed item goes to a small progress file next to the
# journal. Rewriting a whole journal after every item costs shared folder I/O
# that grows with the square of the number of items (300 items: 148 MiB written
# and 442 MiB read back). Losing a progress file is safe: recovery then checks
# the item against Kodi again.
WHOLE_JOURNAL_MAX_ITEMS = 64

# Files of a transaction (backup, journal, progress) stay on the share at least
# this long after the transaction started, then are removed. Until 2.5.0 they
# were never removed: every transaction that changed something left a copy of
# the whole snapshot on the NAS.
SESSION_RETENTION_SECONDS = 7 * 24 * 60 * 60
PRUNE_INTERVAL_SECONDS = 60 * 60
# At most this many not yet examined transactions are opened per pass; each
# one is read once per Kodi run.
PRUNE_MAX_SESSIONS_PER_PASS = 40

_SESSION_ID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_PROGRESS_FILE = re.compile(r"^journal-(" + _SESSION_ID + r")\.(\d{8})\.json$")
_SESSION_FILE = re.compile(r"^(?:journal|backup)-([0-9a-fA-F-]{36})\.")


class TransactionStoreError(RepositoryError):
    """A transaction backup or journal cannot be trusted."""


def _session_id(value):
    try:
        parsed = str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise TransactionStoreError("session ID must be a UUID")
    if parsed != str(value).lower():
        raise TransactionStoreError("session ID must be canonical")
    return parsed


def _start_epoch(document, key):
    """Unix time of the UTC 'YYYY-MM-DD[T ]HH:MM:SS' value in ``document[key]``, or None."""
    try:
        return calendar.timegm(time.strptime(str(document.get(key) or "")[:19].replace(" ", "T"), "%Y-%m-%dT%H:%M:%S"))
    except (ValueError, OverflowError):
        return None


class TransactionStore(object):
    """Store immutable pre-write backups and the journal for each session.

    The injected SharedJsonRepository must already use the production-approved
    shared locking mechanism. A missing or invalid journal is never treated as
    an empty transaction when the active-session marker points to it.

    With ``backend`` (the repository's backend) the store also keeps and
    removes the progress files of large journals and can remove the files of
    old transactions (``prune_old_sessions``); ``active_session_id`` must then
    return the session ID of the unfinished shared operation, or None.
    """

    def __init__(self, repository, base_path, max_records=100000, backend=None,
                 active_session_id=None, whole_journal_max_items=WHOLE_JOURNAL_MAX_ITEMS):
        if repository is None:
            raise ValueError("repository is required")
        if not isinstance(base_path, str) or not base_path.strip():
            raise ValueError("base_path must be a non-empty string")
        if type(max_records) is not int or max_records < 1:
            raise ValueError("max_records must be a positive integer")
        if whole_journal_max_items < 0:
            raise ValueError("whole_journal_max_items must not be negative")
        self._repository = repository
        self._base = base_path.rstrip("/")
        self._backup_dir = self._base + "/transactions/backups"
        self._journal_dir = self._base + "/transactions/journals"
        self._max_records = max_records
        self._backend = backend
        self._active_session_id = active_session_id
        self._whole_max = whole_journal_max_items
        self._persisted = {}        # session ID -> journal as last stored or loaded
        self._progress_count = {}   # session ID -> number of its last progress file
        self._pruned_at = None      # time of the last prune pass
        self._prune_known = {}      # session ID -> start time (None: unknown)

    def backup_path(self, session_id):
        return self._backup_dir + "/backup-" + _session_id(session_id) + ".json"

    def journal_path(self, session_id):
        return self._journal_dir + "/journal-" + _session_id(session_id) + ".json"

    def _progress_path(self, session_id, number):
        return self._journal_dir + "/journal-" + session_id + ".{0:08d}.json".format(number)

    def save_backup(self, snapshot, session_id):
        """Persist and read-back validate the pre-mutation snapshot."""
        path = self.backup_path(session_id)
        try:
            validate_snapshot(snapshot, max_records=self._max_records)
            if self._repository.load(path) is not None:
                raise TransactionStoreError("backup already exists for this session")
            if not self._repository.save(path, snapshot):
                raise TransactionStoreError("backup save did not report success")
            stored = self._repository.load(path)
            if stored != snapshot:
                raise TransactionStoreError("backup read-back does not match the snapshot")
        except TransactionStoreError:
            raise
        except Exception as exc:
            raise TransactionStoreError("Cannot persist transaction backup: {}".format(exc))
        return path

    @staticmethod
    def _same_plan(previous, journal):
        """True when both journals describe the same items in the same order (the plan never changes)."""
        old, new = previous.get("items"), journal.get("items")
        if not isinstance(old, list) or len(old) != len(new):
            return False
        for before, after in zip(old, new):
            if not isinstance(before, dict):
                return False
            if any(before.get(key) != after.get(key) for key in ITEM_PLAN_KEYS):
                return False
        return True

    @staticmethod
    def _item_changes(previous, journal):
        """Per item whose status keys changed: the keys to set and the keys to remove."""
        changes = []
        for index, (old, new) in enumerate(zip(previous["items"], journal["items"])):
            if old == new:
                continue
            set_keys = {key: copy.deepcopy(value) for key, value in new.items() if key not in ITEM_PLAN_KEYS and value != old.get(key)}
            unset_keys = [key for key in old if key not in ITEM_PLAN_KEYS and key not in new]
            changes.append({"index": index, "set": set_keys, "unset": sorted(unset_keys)})
        return changes

    def _progress_files(self, session_id):
        """Progress files of one session, in the order they were written."""
        try:
            _dirs, files = self._backend.listdir(self._journal_dir)
        except Exception:
            return []
        found = []
        for name in files or []:
            if not isinstance(name, str):
                continue
            match = _PROGRESS_FILE.match(name)
            if match and match.group(1) == session_id:
                found.append((int(match.group(2)), name))
        return [name for _number, name in sorted(found)]

    def _store_item_changes(self, session_id, previous, journal):
        changes = self._item_changes(previous, journal)
        if changes:
            number = self._progress_count.get(session_id, 0) + 1
            document = {
                "format": PROGRESS_FORMAT,
                "session_id": session_id,
                "number": number,
                "items": changes,
            }
            target = self._progress_path(session_id, number)
            try:
                # Written in place without a temporary file: a torn file is
                # refused when the journal is loaded, and the item is then
                # checked against Kodi again.
                if self._backend.write_text(target, encode_json(document)) is not True:
                    raise TransactionStoreError("journal progress save did not report success")
            except TransactionStoreError:
                raise
            except Exception as exc:
                raise TransactionStoreError("Cannot persist transaction journal progress: {}".format(exc))
            self._progress_count[session_id] = number
        self._persisted[session_id] = copy.deepcopy(journal)

    def _remove_progress(self, session_id):
        """Remove the progress files of a session that is about to be rewritten as a whole."""
        removed = 0
        for name in self._progress_files(session_id):
            try:
                self._backend.delete(self._journal_dir + "/" + name)
                removed += 1
            except Exception as exc:
                # An older file is harmless: it is applied over the new journal and only makes recovery check an item again.
                logger.debug("Transaction journal progress file %s not removed: %s", name, exc)
        return removed

    def persist_journal(self, journal):
        """Persist a complete, correctly keyed journal.

        A journal of more than ``whole_journal_max_items`` items is written as
        a whole when it is new and whenever its state (status, error, end
        time) changes. In between only the items whose status changed are
        stored, each change in a small progress file next to the journal.
        """
        if not isinstance(journal, dict):
            raise TransactionStoreError("journal must be an object")
        if journal.get("format") != JOURNAL_FORMAT:
            raise TransactionStoreError("journal format is unsupported")
        if journal.get("schema_version") != JOURNAL_SCHEMA_VERSION:
            raise TransactionStoreError("journal schema is unsupported")
        session_id = _session_id(journal.get("session_id"))
        if not isinstance(journal.get("client_id"), str) or not journal["client_id"].strip():
            raise TransactionStoreError("journal client ID is invalid")
        if journal.get("status") not in ("prepared", "applying", "needs_recovery", "committed", "aborted"):
            raise TransactionStoreError("journal status is invalid")
        items = journal.get("items")
        if not isinstance(items, list) or not items:
            raise TransactionStoreError("journal must contain at least one transaction item")
        path = self.journal_path(session_id)
        previous = self._persisted.get(session_id)
        in_parts = (previous is not None and self._backend is not None
                    and len(items) > self._whole_max and self._same_plan(previous, journal))
        try:
            if in_parts and not self._state_changed(previous, journal):
                self._store_item_changes(session_id, previous, journal)
                return True
            if in_parts:
                # The journal will hold every item status again.
                self._remove_progress(session_id)
            if not self._repository.save(path, journal):
                raise TransactionStoreError("journal save did not report success")
            stored = self._repository.load(path)
            if stored != journal:
                raise TransactionStoreError("journal read-back does not match the saved journal")
        except TransactionStoreError:
            raise
        except Exception as exc:
            raise TransactionStoreError("Cannot persist transaction journal: {}".format(exc))
        self._persisted[session_id] = copy.deepcopy(journal)
        return True

    @staticmethod
    def _state_changed(previous, journal):
        return any(journal.get(key) != previous.get(key) for key in JOURNAL_STATE_KEYS)

    def _apply_progress(self, session_id, journal):
        """Apply the progress files of a session to its journal, oldest first.

        A file that cannot be read or is not a progress file of this session
        ends the list: the items from there on keep the status in the journal,
        so recovery checks them against Kodi again.
        """
        last = self._progress_count.get(session_id, 0)
        for name in self._progress_files(session_id):
            number = int(_PROGRESS_FILE.match(name).group(2))
            try:
                document = self._repository.load(self._journal_dir + "/" + name)
                self._check_progress(document, session_id, number, journal)
            except Exception as exc:
                logger.warning(
                    "Transaction journal progress file %s cannot be used; from there on items are checked against Kodi again: %s",
                    name, exc)
                break
            for change in document["items"]:
                item = journal["items"][change["index"]]
                item.update(change["set"])
                for key in change["unset"]:
                    item.pop(key, None)
            last = number
        self._progress_count[session_id] = max(self._progress_count.get(session_id, 0), last)
        return journal

    @staticmethod
    def _check_progress(document, session_id, number, journal):
        if not isinstance(document, dict) or document.get("format") != PROGRESS_FORMAT:
            raise TransactionStoreError("Journal progress format is unsupported")
        if document.get("session_id") != session_id or document.get("number") != number:
            raise TransactionStoreError("Journal progress does not belong to this file")
        changes = document.get("items")
        if not isinstance(changes, list):
            raise TransactionStoreError("Journal progress has no items")
        for change in changes:
            if (not isinstance(change, dict) or type(change.get("index")) is not int
                    or not 0 <= change["index"] < len(journal["items"])
                    or not isinstance(change.get("set"), dict) or not isinstance(change.get("unset"), list)):
                raise TransactionStoreError("Journal progress has an invalid item")
            if (any(key in ITEM_PLAN_KEYS for key in change["set"])
                    or any(key in ITEM_PLAN_KEYS for key in change["unset"])):
                raise TransactionStoreError("Journal progress may only change item statuses")

    def load_journal(self, session_id):
        """Load a journal required by an active marker; never invent an empty one."""
        canonical = _session_id(session_id)
        path = self.journal_path(canonical)
        try:
            journal = self._repository.load(path)
        except Exception as exc:
            raise TransactionStoreError("Cannot load transaction journal: {}".format(exc))
        if journal is None:
            raise TransactionStoreError("Active session has no durable transaction journal")
        if not isinstance(journal, dict) or journal.get("session_id") != canonical:
            raise TransactionStoreError("Journal session ID does not match its canonical filename")
        if journal.get("format") != JOURNAL_FORMAT or journal.get("schema_version") != JOURNAL_SCHEMA_VERSION:
            raise TransactionStoreError("Journal format/schema is unsupported")
        if not isinstance(journal.get("items"), list):
            raise TransactionStoreError("Journal has no items")
        if self._backend is not None:
            journal = self._apply_progress(canonical, journal)
        self._persisted[canonical] = copy.deepcopy(journal)
        return journal

    def prune_old_sessions(self, now_epoch, keep_seconds=SESSION_RETENTION_SECONDS,
                           interval=PRUNE_INTERVAL_SECONDS, max_sessions=PRUNE_MAX_SESSIONS_PER_PASS):
        """Remove the files of transactions that started more than ``keep_seconds`` ago.

        Only the transaction named by the active-operation marker is kept
        whatever its age: every other one is finished or abandoned, because
        only a marker makes a transaction recovered. At most ``max_sessions``
        transactions not yet examined are opened per pass, so the first pass
        after a long use does not read every old journal at once. Never raises;
        returns a summary dict, or None when nothing was examined.
        """
        if self._backend is None or self._active_session_id is None:
            return None
        now = float(now_epoch)
        if self._pruned_at is not None and now - self._pruned_at < float(interval):
            return None
        self._pruned_at = now
        try:
            active = self._active_session_id()
        except Exception as exc:
            # Without knowing the active transaction nothing is removed.
            logger.warning("Old transactions not removed: the active-operation marker cannot be read: %s", exc)
            return None
        cutoff = now - float(keep_seconds)
        files = {}
        for directory in (self._journal_dir, self._backup_dir):
            try:
                _dirs, names = self._backend.listdir(directory)
            except Exception as exc:
                logger.debug("Transactions not listed in %s: %s", directory, exc)
                continue
            for name in names or []:
                if not isinstance(name, str):
                    continue
                match = _SESSION_FILE.match(name)
                if match:
                    files.setdefault(match.group(1).lower(), []).append(directory + "/" + name)
        summary = {"examined": 0, "deleted_sessions": 0, "deleted_files": 0}
        for session_id in sorted(files):
            if summary["examined"] >= max_sessions:
                break
            if session_id == active or session_id in self._prune_known:
                continue
            summary["examined"] += 1
            started = self._session_start(session_id)
            self._prune_known[session_id] = started
        for session_id, started in sorted(self._prune_known.items()):
            if started is None or started > cutoff or session_id == active:
                continue
            summary["deleted_sessions"] += 1
            for path in files.get(session_id, []):
                try:
                    self._backend.delete(path)
                    summary["deleted_files"] += 1
                except Exception as exc:
                    logger.debug("Old transaction file %s not removed: %s", path, exc)
            self._prune_known.pop(session_id, None)
        return summary

    def _session_start(self, session_id):
        """Start time of a transaction from its journal, else from its backup; None when unknown."""
        for path, key in ((self.journal_path(session_id), "started_at"),
                          (self.backup_path(session_id), "generated_at")):
            try:
                if not self._backend.exists(path):
                    continue
                document = self._repository.load(path)
            except Exception as exc:
                logger.debug("Transaction file %s not read before removing old transactions: %s", path, exc)
                continue
            if isinstance(document, dict):
                started = _start_epoch(document, key)
                if started is not None:
                    return started
        return None
