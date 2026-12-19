# -*- coding: utf-8 -*-
# -------------------------------------------------------------------------
# KodiBridge by Sudoizm
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
# -------------------------------------------------------------------------
"""Regression tests for the 2.5.0 code-audit fixes."""
import json
import os
import sys
import time
import unittest
import uuid
from copy import deepcopy
from unittest.mock import MagicMock, patch

for _name in ("xbmc", "xbmcaddon", "xbmcgui", "xbmcvfs"):
    sys.modules.setdefault(_name, MagicMock())

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
for _path in (REPO_ROOT, os.path.join(REPO_ROOT, "service.sudosync")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from resources.lib.sudosync_v2.kodi_rpc import KodiRpcError  # noqa: E402
from resources.lib.sudosync_v2.runtime import ProcessLocalLockFactory, build_v2_runtime  # noqa: E402
from resources.lib.sudosync_v2.storage import (  # noqa: E402
    MIN_DOCUMENT_BYTES, RepositoryError, SharedJsonRepository, document_limit_bytes,
)
from resources.lib.sudosync_v2.transaction import TransactionError  # noqa: E402
from resources.lib.sudosync_v2.transaction_store import (  # noqa: E402
    PROGRESS_FORMAT, TransactionStore, TransactionStoreError,
)
from tests.test_sudosync_v2_runtime import InMemorySharedBackend, Lock as NoopLock  # noqa: E402

CLIENT_A = "12345678-1234-4234-8234-123456789012"
CLIENT_B = "22345678-1234-4234-8234-123456789012"
SESSION = "32345678-1234-4234-8234-123456789012"
BASE = "smb://nas/Wideo/.KodiBridge"
JOURNALS = BASE + "/transactions/journals"
BACKUPS = BASE + "/transactions/backups"
NOW = 1800000000.0  # 2027-01-15


def daystamp(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


class CountingBackend(InMemorySharedBackend):
    """In-memory share that counts the bytes written and read."""

    def __init__(self):
        super(CountingBackend, self).__init__()
        self.written = 0
        self.read = 0
        self.write_calls = 0
        self.deleted = []

    def write_text(self, path, text):
        self.write_calls += 1
        self.written += len(text.encode("utf-8"))
        return super(CountingBackend, self).write_text(path, text)

    def read_text(self, path):
        text = super(CountingBackend, self).read_text(path)
        self.read += len(text.encode("utf-8"))
        return text

    def delete(self, path):
        removed = super(CountingBackend, self).delete(path)
        if removed:
            self.deleted.append(path)
        return removed


class LibraryKodi(object):
    """Kodi library of ``count`` movies and no episodes."""

    def __init__(self, count, playcount=0):
        self.items = {}
        for index in range(count):
            number = index + 1
            self.items[number] = {
                "movieid": number, "title": "Movie %d" % number,
                "uniqueid": {"imdb": "tt%07d" % number,
                             "sudosync": str(uuid.uuid5(uuid.NAMESPACE_URL, "movie-%d" % number))},
                "playcount": playcount,
                "lastplayed": "2026-12-01 20:00:00" if playcount else "",
                "resume": {"position": 0.0, "total": 0.0}, "userrating": 0,
            }
        self.playing = False
        self.writes = []
        self.fail_on = set()

    def is_video_playing(self):
        return self.playing

    def get_movies(self):
        return [dict(item) for item in self.items.values()]

    def get_episodes(self):
        return []

    def get_movie_details(self, movie_id):
        if movie_id not in self.items:
            raise KodiRpcError("VideoLibrary.GetMovieDetails failed (-32602): Invalid params", code=-32602)
        return dict(self.items[movie_id])

    def set_movie_details(self, movie_id, changes):
        if movie_id in self.fail_on:
            raise KodiRpcError("VideoLibrary.SetMovieDetails failed (-1): Internal error", code=-1)
        self.writes.append(movie_id)
        self.items[movie_id].update(deepcopy(changes))
        return "OK"


def journal_with(count, status="applying"):
    return {
        "format": "SudoSync v2 transaction journal",
        "schema_version": 1,
        "session_id": SESSION,
        "client_id": CLIENT_A,
        "status": status,
        "started_at": daystamp(NOW),
        "finished_at": "",
        "backup_ref": BACKUPS + "/backup-" + SESSION + ".json",
        "items": [{
            "type": "movie", "kodi_id": number,
            "identity": ["sudosync:" + str(uuid.uuid5(uuid.NAMESPACE_URL, "movie-%d" % number))],
            "before": {"playcount": 0}, "after": {"playcount": 1},
            "changes": {"playcount": 1}, "status": "pending",
        } for number in range(1, count + 1)],
        "error": "",
    }


class TestDocumentLimit(unittest.TestCase):
    def test_limit_follows_the_record_limit(self):
        self.assertEqual(document_limit_bytes(), MIN_DOCUMENT_BYTES)
        self.assertEqual(document_limit_bytes(2000), MIN_DOCUMENT_BYTES)
        self.assertEqual(document_limit_bytes("many"), MIN_DOCUMENT_BYTES)
        self.assertEqual(document_limit_bytes(100000), 100000 * 4096)
        # A record takes about 1 KiB in a snapshot and at most about 2 KiB in a journal.
        self.assertGreaterEqual(document_limit_bytes(100000) / 100000.0, 2 * 1024)

    def test_library_larger_than_8_mib_is_published(self):
        # Before 2.5.0: "JSON document exceeds the configured size limit" for any library of more than about 8,900 items.
        backend = InMemorySharedBackend()
        runtime = build_v2_runtime(LibraryKodi(9600), backend, BASE, ProcessLocalLockFactory(), CLIENT_A, "Salon")
        result = runtime.sync_cycle()
        self.assertEqual(result["status"], "no_changes")
        published = result["published_snapshot_path"]
        self.assertIsNotNone(published)
        self.assertGreater(len(backend.files[published].encode("utf-8")), 8 * 1024 * 1024)
        self.assertEqual(len(runtime.catalog.load_peers(exclude_client_id=CLIENT_B)), 1)
        # Its backup is not refused either.
        self.assertEqual(runtime.transaction_store.save_backup(result["preview"]["snapshot"], SESSION),
                         BACKUPS + "/backup-" + SESSION + ".json")

    def test_small_documents_keep_the_fixed_limit(self):
        with self.assertRaisesRegex(RepositoryError, "size limit"):
            SharedJsonRepository(InMemorySharedBackend(), NoopLock()).save(BASE + "/x.json", {"x": "y" * (8 * 1024 * 1024)})


class TestJournalProgress(unittest.TestCase):
    def setUp(self):
        self.backend = CountingBackend()
        self.repository = SharedJsonRepository(self.backend, lambda path: NoopLock())
        self.saves = []
        original_save = self.repository.save

        def counted_save(path, value):
            self.saves.append(path)
            return original_save(path, value)

        self.repository.save = counted_save
        self.store = TransactionStore(self.repository, BASE, backend=self.backend, whole_journal_max_items=2)
        self.journal_path = JOURNALS + "/journal-" + SESSION + ".json"

    def progress_files(self):
        _dirs, names = self.backend.listdir(JOURNALS)
        return [name for name in names if name.startswith("journal-" + SESSION + ".0")]

    def test_small_journal_is_rewritten_as_a_whole_after_every_step(self):
        store = TransactionStore(self.repository, BASE, backend=self.backend)
        journal = journal_with(3, status="prepared")
        store.persist_journal(deepcopy(journal))
        journal["items"][0].update(status="applying", started_at=daystamp(NOW))
        store.persist_journal(deepcopy(journal))
        self.assertEqual(self.saves, [self.journal_path, self.journal_path])
        self.assertEqual(self.progress_files(), [])
        self.assertEqual(store.load_journal(SESSION), journal)

    def test_large_journal_stores_only_the_items_that_changed(self):
        journal = journal_with(3, status="prepared")
        self.store.persist_journal(deepcopy(journal))
        journal["status"] = "applying"
        self.store.persist_journal(deepcopy(journal))
        self.assertEqual(self.saves, [self.journal_path, self.journal_path])

        journal["items"][0].update(status="applying", started_at=daystamp(NOW))
        self.store.persist_journal(deepcopy(journal))
        journal["items"][0].update(status="verified", verified_at=daystamp(NOW))
        self.store.persist_journal(deepcopy(journal))
        self.assertEqual(self.saves, [self.journal_path, self.journal_path])
        self.assertEqual(self.progress_files(), ["journal-" + SESSION + ".00000001.json",
                                                "journal-" + SESSION + ".00000002.json"])
        first = json.loads(self.backend.files[JOURNALS + "/journal-" + SESSION + ".00000001.json"])
        self.assertEqual(first["format"], PROGRESS_FORMAT)
        self.assertEqual(first["items"], [{"index": 0, "set": {"status": "applying", "started_at": daystamp(NOW)}, "unset": []}])
        # The journal itself still holds the plan as prepared.
        stored = self.repository.load(self.journal_path)
        self.assertEqual([item["status"] for item in stored["items"]], ["pending"] * 3)

        # A new process (new store) assembles the same journal from both.
        restarted = TransactionStore(self.repository, BASE, backend=self.backend, whole_journal_max_items=2)
        self.assertEqual(restarted.load_journal(SESSION), journal)
        journal["items"][2].update(status="superseded", superseded_reason="item_missing")
        restarted.persist_journal(deepcopy(journal))
        self.assertEqual(self.progress_files()[-1], "journal-" + SESSION + ".00000003.json")

    def test_state_change_rewrites_the_whole_journal_and_removes_the_progress_files(self):
        journal = journal_with(3, status="prepared")
        self.store.persist_journal(deepcopy(journal))
        journal["status"] = "applying"
        self.store.persist_journal(deepcopy(journal))
        journal["items"][0].update(status="verified", verified_at=daystamp(NOW))
        self.store.persist_journal(deepcopy(journal))
        self.assertEqual(len(self.progress_files()), 1)
        journal["status"] = "committed"
        journal["finished_at"] = daystamp(NOW)
        self.store.persist_journal(deepcopy(journal))
        self.assertEqual(self.progress_files(), [])
        self.assertEqual(len(self.saves), 3)
        self.assertEqual(self.repository.load(self.journal_path), journal)
        self.assertEqual(TransactionStore(self.repository, BASE, backend=self.backend).load_journal(SESSION), journal)

    def test_unreadable_progress_file_ends_the_list(self):
        journal = journal_with(3, status="applying")
        self.store.persist_journal(deepcopy(journal))
        journal["items"][0].update(status="verified", verified_at=daystamp(NOW))
        self.store.persist_journal(deepcopy(journal))
        journal["items"][1].update(status="verified", verified_at=daystamp(NOW))
        self.store.persist_journal(deepcopy(journal))
        self.backend.files[JOURNALS + "/journal-" + SESSION + ".00000002.json"] = "{\"format\": \"SudoSync v2 tran"
        loaded = TransactionStore(self.repository, BASE, backend=self.backend, whole_journal_max_items=2).load_journal(SESSION)
        self.assertEqual([item["status"] for item in loaded["items"]], ["verified", "pending", "pending"])

    def test_progress_file_that_changes_the_plan_is_refused(self):
        journal = journal_with(3, status="applying")
        self.store.persist_journal(deepcopy(journal))
        forged = {"format": PROGRESS_FORMAT, "session_id": SESSION, "number": 1,
                  "items": [{"index": 0, "set": {"changes": {"playcount": 99}}, "unset": []}]}
        self.backend.files[JOURNALS + "/journal-" + SESSION + ".00000001.json"] = json.dumps(forged)
        loaded = self.store.load_journal(SESSION)
        self.assertEqual(loaded, journal)

    def test_failed_progress_write_is_an_error_and_keeps_the_last_stored_state(self):
        journal = journal_with(3, status="applying")
        self.store.persist_journal(deepcopy(journal))
        self.backend.write_text = lambda path, text: False
        journal["items"][0].update(status="applying", started_at=daystamp(NOW))
        with self.assertRaisesRegex(TransactionStoreError, "progress"):
            self.store.persist_journal(deepcopy(journal))
        self.assertEqual(self.store.load_journal(SESSION)["items"][0]["status"], "pending")


class TestTransactionWithProgressFiles(unittest.TestCase):
    MARKER = BASE + "/transactions/active-operation.json"

    def runtimes(self, kodi_a, kodi_b):
        backend = CountingBackend()
        source = build_v2_runtime(kodi_a, backend, BASE, ProcessLocalLockFactory(), CLIENT_A, "Salon")
        target = build_v2_runtime(kodi_b, backend, BASE, ProcessLocalLockFactory(), CLIENT_B, "Sypialnia")
        self.assertEqual(source.sync_cycle()["status"], "no_changes")
        return backend, target

    def journal_files(self, backend):
        names = backend.listdir(JOURNALS)[1]
        headers = [name for name in names if ".0000" not in name and not name.endswith(".bak")]
        self.assertEqual(len(headers), 1, names)
        return headers[0], names

    def test_many_items_cost_a_linear_amount_of_shared_folder_io(self):
        # Before 2.5.0 the whole journal was rewritten after every item: 300 items wrote 148 MiB and read back 442 MiB.
        count = 150
        backend, target = self.runtimes(LibraryKodi(count, playcount=1), LibraryKodi(count))
        result = target.sync_cycle()
        self.assertEqual(result["status"], "committed")
        self.assertEqual(result["applied_count"], count)
        self.assertLess(backend.written, count * 16 * 1024)
        header, names = self.journal_files(backend)
        self.assertEqual(names, [header, header + ".bak"])
        stored = json.loads(backend.files[JOURNALS + "/" + header])
        self.assertEqual(stored["status"], "committed")
        self.assertEqual([item["status"] for item in stored["items"]], ["verified"] * count)

    def test_interrupted_large_transaction_is_recovered_by_the_next_start(self):
        count = 5
        backend, target = self.runtimes(LibraryKodi(count, playcount=1), LibraryKodi(count))
        target.transaction_store._whole_max = 2
        kodi = target.sync_engine._kodi
        kodi.fail_on = {3}
        with self.assertRaisesRegex(TransactionError, "partial write"):
            target.sync_cycle()
        self.assertTrue(backend.exists(self.MARKER))
        self.assertEqual(kodi.writes, [1, 2])
        header, names = self.journal_files(backend)
        stored = json.loads(backend.files[JOURNALS + "/" + header])
        self.assertEqual(stored["status"], "needs_recovery")
        self.assertEqual([item["status"] for item in stored["items"]],
                         ["verified", "verified", "applying", "pending", "pending"])

        # Kodi starts again (new store) with the write working.
        kodi.fail_on = set()
        recovered = build_v2_runtime(kodi, backend, BASE, ProcessLocalLockFactory(), CLIENT_B, "Sypialnia")
        result = recovered.recover()
        self.assertEqual(result["status"], "ready")
        self.assertEqual((result["recovery"]["status"], result["recovery"]["already_committed"], result["recovery"]["superseded"]),
                         ("recovered", False, []))
        self.assertEqual(kodi.writes, [1, 2, 3, 4, 5])
        self.assertTrue(all(item["playcount"] == 1 for item in kodi.items.values()))
        self.assertFalse(backend.exists(self.MARKER))
        self.assertEqual(self.journal_files(backend)[1], [header, header + ".bak"])
        self.assertEqual(json.loads(backend.files[JOURNALS + "/" + header])["status"], "committed")

    def test_journal_as_left_by_a_crash_in_the_middle_of_a_large_transaction_is_recovered(self):
        count = 4
        backend, target = self.runtimes(LibraryKodi(count, playcount=1), LibraryKodi(count))
        store = TransactionStore(SharedJsonRepository(backend, lambda path: NoopLock()), BASE, backend=backend, whole_journal_max_items=2)
        journal = journal_with(count, status="applying")
        journal["client_id"] = CLIENT_B
        store.persist_journal(deepcopy(journal))
        journal["items"][0].update(status="applying", started_at=daystamp(NOW))
        store.persist_journal(deepcopy(journal))
        journal["items"][0].update(status="verified", verified_at=daystamp(NOW))
        store.persist_journal(deepcopy(journal))
        journal["items"][1].update(status="applying", started_at=daystamp(NOW))
        store.persist_journal(deepcopy(journal))
        self.assertEqual(len([name for name in backend.listdir(JOURNALS)[1] if ".0000" in name]), 3)
        backend.files[self.MARKER] = json.dumps({
            "format": "SudoSync v2 active operation", "schema_version": 1, "session_id": SESSION,
            "client_id": CLIENT_B, "started_at": daystamp(NOW)})
        kodi = target.sync_engine._kodi
        # Item 1 was written and verified, the write of item 2 landed, items 3 and 4 were not touched.
        kodi.items[1]["playcount"] = 1
        kodi.items[2]["playcount"] = 1
        self.assertEqual(target.recover()["status"], "ready")
        self.assertEqual(kodi.writes, [3, 4])
        self.assertTrue(all(item["playcount"] == 1 for item in kodi.items.values()))
        self.assertFalse(backend.exists(self.MARKER))


class TestPruneOldSessions(unittest.TestCase):
    def setUp(self):
        self.backend = InMemorySharedBackend()
        self.repository = SharedJsonRepository(self.backend, lambda path: NoopLock())
        self.active = [None]
        self.store = TransactionStore(self.repository, BASE, backend=self.backend,
                                      active_session_id=lambda: self.active[0])

    def session(self, name, age_days, status="committed"):
        session_id = str(uuid.uuid5(uuid.NAMESPACE_URL, name))
        journal = {
            "format": "SudoSync v2 transaction journal", "schema_version": 1, "session_id": session_id,
            "client_id": CLIENT_A, "status": status, "started_at": daystamp(NOW - age_days * 86400),
            "finished_at": "", "backup_ref": "", "items": [], "error": "",
        }
        if status is not None:
            self.repository.save(JOURNALS + "/journal-" + session_id + ".json", journal)
            self.repository.save(JOURNALS + "/journal-" + session_id + ".json", journal)
        snapshot = {"format": "SudoSync v2 snapshot", "schema_version": 1,
                    "client": {"id": CLIENT_A, "name": "Salon"}, "generated_at": daystamp(NOW - age_days * 86400),
                    "movies": [], "episodes": []}
        self.repository.save(BACKUPS + "/backup-" + session_id + ".json", snapshot)
        return session_id

    def names(self):
        return sorted(name for path in self.backend.files for name in [path.replace(BASE + "/transactions/", "")])

    def test_transactions_older_than_the_retention_are_removed(self):
        old = self.session("old", 30)
        recent = self.session("recent", 2)
        self.assertEqual(self.store.prune_old_sessions(NOW), {"examined": 2, "deleted_sessions": 1, "deleted_files": 3})
        self.assertEqual(self.names(), [
            "backups/backup-" + recent + ".json", "journals/journal-" + recent + ".json", "journals/journal-" + recent + ".json.bak"])
        self.assertEqual(self.repository.load(JOURNALS + "/journal-" + recent + ".json")["status"], "committed")
        self.assertNotIn(old, self.names())

    def test_transaction_of_the_active_marker_is_kept_whatever_its_age(self):
        active = self.session("active", 30, status="applying")
        self.session("abandoned", 30, status="needs_recovery")
        self.active[0] = active
        self.store.prune_old_sessions(NOW)
        self.assertTrue(self.backend.exists(JOURNALS + "/journal-" + active + ".json"))
        self.assertTrue(self.backend.exists(BACKUPS + "/backup-" + active + ".json"))
        self.assertFalse(self.backend.exists(BACKUPS + "/backup-" + str(uuid.uuid5(uuid.NAMESPACE_URL, "abandoned")) + ".json"))

    def test_passes_are_an_hour_apart_and_each_opens_a_bounded_number_of_transactions(self):
        for index in range(100):
            self.session("old-%d" % index, 30)
        first = self.store.prune_old_sessions(NOW)
        self.assertEqual(first["deleted_sessions"], 40)
        self.assertIsNone(self.store.prune_old_sessions(NOW + 60))
        self.assertEqual(self.store.prune_old_sessions(NOW + 3601)["deleted_sessions"], 40)
        self.assertEqual(self.store.prune_old_sessions(NOW + 7202)["deleted_sessions"], 20)
        self.assertEqual(self.names(), [])
        # Each journal is read once per Kodi run.
        self.assertEqual(self.store.prune_old_sessions(NOW + 10803), {"examined": 0, "deleted_sessions": 0, "deleted_files": 0})

    def test_nothing_is_removed_while_the_active_marker_cannot_be_read(self):
        self.session("old", 30)
        self.store._active_session_id = lambda: (_ for _ in ()).throw(IOError("share unavailable"))
        self.assertIsNone(self.store.prune_old_sessions(NOW))
        self.assertEqual(len(self.names()), 3)

    def test_backup_without_a_journal_is_removed_by_its_own_date(self):
        orphan = self.session("orphan", 30, status=None)
        self.assertEqual(self.store.prune_old_sessions(NOW)["deleted_files"], 1)
        self.assertEqual(self.names(), [])

    def test_transaction_whose_date_is_unknown_is_kept(self):
        kept = str(uuid.uuid5(uuid.NAMESPACE_URL, "undated"))
        self.backend.files[BACKUPS + "/backup-" + kept + ".json"] = "not json"
        self.store.prune_old_sessions(NOW)
        self.assertTrue(self.backend.exists(BACKUPS + "/backup-" + kept + ".json"))

    def test_store_without_backend_never_prunes(self):
        self.assertIsNone(TransactionStore(self.repository, BASE).prune_old_sessions(NOW))


if __name__ == "__main__":
    unittest.main()
