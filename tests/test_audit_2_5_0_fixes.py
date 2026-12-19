# -*- coding: utf-8 -*-
# -------------------------------------------------------------------------
# KodiBridge by Sudoizm
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
# -------------------------------------------------------------------------
"""Regression tests for the 2.5.0 code-audit fixes."""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import uuid
import zipfile
from copy import deepcopy
from unittest.mock import MagicMock, patch

for _name in ("xbmc", "xbmcaddon", "xbmcgui", "xbmcvfs"):
    sys.modules.setdefault(_name, MagicMock())

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
for _path in (REPO_ROOT, os.path.join(REPO_ROOT, "service.sudosync")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import default as default_module  # noqa: E402
import service as sudosync_service  # noqa: E402
from resources.lib import sudosync_bootstrap as bootstrap  # noqa: E402
from resources.lib import sudosync_core as sudosync_core  # noqa: E402
from resources.lib.sudosync_i18n import tr  # noqa: E402
from resources.lib.sudosync_v2.kodi_rpc import (
    KodiJsonRpcAdapter, KodiRpcError, LibraryChangedError, OperationAborted,
)  # noqa: E402
from resources.lib.sudosync_v2.snapshot import SnapshotBuildError, build_snapshot  # noqa: E402
from resources.lib.sudosync_v2.runtime import ProcessLocalLockFactory, build_v2_runtime  # noqa: E402
from resources.lib.sudosync_v2.session import SharedOperationCoordinator  # noqa: E402
from resources.lib.sudosync_v2.storage import (  # noqa: E402
    MIN_DOCUMENT_BYTES, RepositoryError, SharedJsonRepository, document_limit_bytes,
)
from resources.lib.sudosync_v2.transaction import TransactionError  # noqa: E402
from resources.lib.sudosync_v2.transaction_store import (  # noqa: E402
    PROGRESS_FORMAT, TransactionStore, TransactionStoreError,
)
from tests.test_audit_v2_service_and_rollback import VirtualXbmcVfs  # noqa: E402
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


LEASE_BASE = "smb://nas/Wideo/.KodiBridge/"


class TestLeaseOwnership(unittest.TestCase):
    def refresh(self, lease, now):
        with patch.object(bootstrap, "_read_json_file", return_value=("VALID", dict(lease))), \
                patch.object(bootstrap, "_local_client_identity", return_value=("client-Local", "Salon")), \
                patch.object(bootstrap, "_get_local_addon_version", return_value=""), \
                patch.object(bootstrap, "_write_json_file", return_value=True) as write:
            ok = bootstrap.refresh_network_active_kodi_lease(LEASE_BASE, now_epoch=now)
        return ok, write

    def test_lease_of_another_kodi_is_a_takeover_whatever_its_timestamp_says(self):
        # Until 2.5.0 a lease that looked older than the TTL was overwritten. With a wrong clock on one device
        # that let two Kodi run at once, each overwriting the other's lease every minute.
        for stamp in (1000.0, 99999.0):  # long ago by our clock, and in the future
            ok, write = self.refresh({"client_id": "client-Peer", "client_name": "Sypialnia", "updated_at_epoch": stamp}, 5000.0)
            self.assertFalse(ok, stamp)
            write.assert_not_called()

    def test_own_lease_is_refreshed_whatever_its_timestamp_says(self):
        ok, write = self.refresh({"client_id": "client-Local", "updated_at_epoch": 1000.0}, 5000.0)
        self.assertTrue(ok)
        write.assert_called_once()

    def test_lease_refresh_is_due_sixty_seconds_after_the_last_one(self):
        monotonic = bootstrap._LEASE_STATE["last_ok_monotonic"]
        try:
            bootstrap._LEASE_STATE["last_ok_monotonic"] = None
            self.assertTrue(bootstrap.lease_refresh_due())
            bootstrap._LEASE_STATE["last_ok_monotonic"] = time.monotonic()
            self.assertFalse(bootstrap.lease_refresh_due())
            bootstrap._LEASE_STATE["last_ok_monotonic"] = time.monotonic() - 61.0
            self.assertTrue(bootstrap.lease_refresh_due())
        finally:
            bootstrap._LEASE_STATE["last_ok_monotonic"] = monotonic

    def test_active_session_id_names_the_unfinished_operation(self):
        coordinator = SharedOperationCoordinator(
            InMemorySharedBackend(), lambda path: NoopLock(), BASE + "/transactions/active-operation.json")
        self.assertIsNone(coordinator.active_session_id())
        session_id = coordinator.acquire(CLIENT_A)
        self.assertEqual(coordinator.active_session_id(), session_id)


class TestLeaseHeartbeat(unittest.TestCase):
    def heartbeat(self, refresh, due=lambda interval: True, base_path=LEASE_BASE, on_lost=None, tick=0.01):
        return sudosync_service._LeaseHeartbeat(base_path, on_lost or (lambda: None), refresh=refresh, due=due, tick=tick)

    def test_refreshes_when_due_and_stops_the_running_step_when_the_lease_is_lost(self):
        lost = threading.Event()
        calls = []
        results = iter([True, False])

        def refresh(base_path):
            calls.append(base_path)
            return next(results)

        heartbeat = self.heartbeat(refresh, on_lost=lost.set)
        heartbeat.start()
        self.assertTrue(lost.wait(5.0))
        heartbeat.stop()
        self.assertEqual(calls, [LEASE_BASE, LEASE_BASE])
        time.sleep(0.05)
        self.assertEqual(len(calls), 2)
        self.assertIsNone(heartbeat._thread)

    def test_does_not_refresh_while_the_loop_refreshed_the_lease_recently(self):
        calls = []
        heartbeat = self.heartbeat(lambda base_path: calls.append(base_path) or True, due=lambda interval: False)
        heartbeat.start()
        time.sleep(0.05)
        heartbeat.stop()
        self.assertEqual(calls, [])

    def test_follows_the_shared_folder_setting_while_the_service_runs(self):
        calls = []
        current = [LEASE_BASE]
        heartbeat = self.heartbeat(lambda base_path: calls.append(base_path) or True, base_path=lambda: current[0])
        heartbeat.start()
        current[0] = "smb://nas/Elsewhere/.KodiBridge/"
        deadline = time.monotonic() + 5.0
        while not calls and time.monotonic() < deadline:
            time.sleep(0.01)
        heartbeat.stop()
        self.assertEqual(calls, ["smb://nas/Elsewhere/.KodiBridge/"])


class TestLeaseLossWhileAStepRuns(unittest.TestCase):
    def setUp(self):
        self.flag = sudosync_service._LEASE_LOST_WHILE_BUSY
        self.flag["lost"] = False
        self.addCleanup(self.flag.__setitem__, "lost", False)

    def test_abort_check_of_a_running_step_stops_the_step(self):
        monitor = MagicMock()
        monitor.abortRequested.return_value = False
        monitor.scanning = False
        self.assertFalse(sudosync_service._cycle_abort(monitor)())
        self.flag["lost"] = True
        self.assertTrue(sudosync_service._cycle_abort(monitor)())

    def test_interrupted_cycle_is_not_shown_as_a_failure(self):
        v2_runtime = MagicMock()
        v2_runtime.sync_cycle.side_effect = OperationAborted("Transaction aborted by cancellation request")
        monitor = MagicMock()
        monitor.abortRequested.return_value = False
        monitor.scanning = False
        self.flag["lost"] = True
        with patch.object(sudosync_service, "_report_sync_failure") as report_failure, \
                patch.object(sudosync_service, "update_local_status_from_v2") as update_status:
            result = sudosync_service._run_live_cycle(v2_runtime, monitor, False, False, True)
        self.assertEqual((result["busy"], result["lease_lost"], result.get("error")), (True, True, None))
        report_failure.assert_not_called()
        update_status.assert_not_called()


class TestServiceWithoutTheSharedFolder(unittest.TestCase):
    """The NAS restarts: its share is unreachable for a few minutes, longer than the lease lasts."""

    def run_service(self, monitor, acquire_results, peer=None, refresh_result=False):
        import service as sudosync_service
        dialog = MagicMock()
        patches = [
            patch("resources.lib.sudosync_bootstrap.run_bootstrap", return_value=True),
            patch("resources.lib.sudosync_v2.runtime.build_kodi_v2_runtime", return_value=MagicMock()),
            patch.object(sudosync_service, "SudoSyncMonitor", return_value=monitor),
            patch.object(sudosync_service, "addon_settings", return_value={
                "base_path": LEASE_BASE, "client_name": "Salon", "interval_seconds": 300,
                "live_poll_seconds": 60, "live_sync_enabled": False,
            }),
            patch.object(sudosync_service, "read_shared_config", return_value={"initialization": {"completed": False}}),
            patch.object(sudosync_service, "_initial_snapshot_and_analyse"),
            patch.object(sudosync_service.time, "time", return_value=1000.0),
            patch("resources.lib.sudosync_bootstrap.refresh_network_active_kodi_lease", return_value=refresh_result),
            patch("resources.lib.sudosync_bootstrap.is_network_addon_version_newer", return_value=(False, "", "", {})),
            patch("resources.lib.sudosync_bootstrap.find_active_peer_kodi", return_value=peer),
            patch("resources.lib.sudosync_bootstrap.acquire_network_active_kodi_lease", side_effect=acquire_results),
            patch.object(sudosync_service.xbmcgui, "Dialog", return_value=dialog),
            patch("resources.lib.sudosync_bootstrap.release_network_active_kodi_lease"),
        ]
        mocks = [patched.start() for patched in patches]
        try:
            sudosync_service._run_service()
        finally:
            for patched in patches:
                patched.stop()
        return dialog, mocks

    @staticmethod
    def monitor():
        monitor = MagicMock()
        monitor.aborted = False
        monitor.dirty = False
        monitor.scanning = False
        monitor.abortRequested.return_value = False
        return monitor

    def test_service_waits_for_the_folder_and_holds_the_lease_again(self):
        # Until 2.5.0 the service stopped for good and synchronized no more until Kodi was restarted.
        monitor = self.monitor()
        monitor.waitForAbort.side_effect = [False, False, True]
        dialog, mocks = self.run_service(monitor, acquire_results=[False, True])
        refresh, find_peer, acquire, release = mocks[7], mocks[9], mocks[10], mocks[12]
        refresh.assert_called_once()
        self.assertEqual(find_peer.call_count, 2)
        # First try: the folder is still unreachable. Second try, 30 s later: the lease is held again.
        self.assertEqual(acquire.call_count, 2)
        dialog.notification.assert_called_once()
        self.assertEqual(dialog.notification.call_args[0][1], tr(32225))
        # The service ran on: after the lease was regained the loop worked again (the shared configuration
        # is read at the start and once more in the loop; the service that stopped at the loss read it once).
        self.assertGreaterEqual(mocks[4].call_count, 2)
        release.assert_called_once()
        self.assertFalse(sudosync_service._HAS_ACTIVE_LEASE["held"])

    def test_service_stops_when_another_kodi_holds_the_lease_once_the_folder_is_back(self):
        monitor = self.monitor()
        monitor.waitForAbort.side_effect = [False]
        dialog, mocks = self.run_service(monitor, acquire_results=[], peer=("client-Peer", "Sypialnia"))
        mocks[10].assert_not_called()
        dialog.notification.assert_called_once()
        self.assertEqual(dialog.notification.call_args[0][1], tr(32216))
        mocks[12].assert_called_once()


ID_BASE = "smb://nas/Wideo/.KodiBridge"
ID_NAS_LOCK = ID_BASE + "/system/assign_ids.lock"
NFO = "smb://nas/Wideo/Filmy/DomoweWideo.nfo"
CREATED_NFO = "smb://nas/Wideo/Filmy/Nowe.nfo"
ORIGINAL_NFO = (
    b'<?xml version="1.0" encoding="UTF-8"?>\n'
    b"<movie>\n"
    b"  <title>Domowe Wideo</title>\n"
    b"</movie>\n"
)
MOVIE = {"title": "Domowe Wideo", "file": "smb://nas/Wideo/Filmy/DomoweWideo.mkv", "ids": {}, "local": {"movieid": 1}}


class _IdToolsVfs(VirtualXbmcVfs):
    """xbmcvfs of the KodiBridge ID tools: the share in memory, the addon profile on disk."""

    def __init__(self):
        super(_IdToolsVfs, self).__init__()
        self.on_rename = None

    def exists(self, path):
        return os.path.exists(path) or super(_IdToolsVfs, self).exists(path)

    def File(self, path, mode="r"):
        return self.make_file(path, mode)

    def rename(self, src, dst):
        if self.on_rename is not None:
            self.on_rename(src, dst)
        return super(_IdToolsVfs, self).rename(src, dst)


class TestIdAssignmentLockAndManifest(unittest.TestCase):
    """KodiBridge ID tools: the lock of a rollback and the rollback record of an assignment."""

    def setUp(self):
        self.vfs = _IdToolsVfs()
        self.profile = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.profile, True)
        self.local_lock = os.path.join(self.profile, "assign_ids.lock")
        self.manifest_path = os.path.join(self.profile, "assign_ids_manifest.json")
        for patcher in (
            patch.object(sudosync_core, "xbmcvfs", self.vfs),
            patch.object(sudosync_core, "_addon_profile_path", return_value=self.profile),
            patch.object(sudosync_core, "get_or_create_client_id", return_value="this-kodi"),
            patch.object(sudosync_core, "_ASSIGN_IDS_LOCK_HELD", False),
            patch.object(sudosync_core, "addon_settings",
                         return_value={"sudosync_id_enabled": True, "base_path": ID_BASE}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _assign(self, nfo):
        with patch.object(sudosync_core, "collect_library", return_value=([deepcopy(MOVIE)], [])), \
                patch.object(sudosync_core, "_find_best_nfo", return_value=(nfo, False, False)), \
                patch.object(sudosync_core, "rpc", return_value={}):
            return sudosync_core.assign_sudosync_ids(show_notification=False, base_path=ID_BASE)

    def _manifest(self):
        with open(self.manifest_path, "r", encoding="utf-8") as handle:
            return json.load(handle)

    def test_damaged_local_lock_does_not_block(self):
        # Until 2.5.0 a lock file that could not be parsed (Kodi killed while it
        # was rewritten) or one left unlocked stayed for good: every assignment
        # answered "already running", and the service, seeing no busy lock,
        # collected the library again in every cycle.
        for content in ('{"locked": true, "times', '{"locked": false, "timestamp": 0.0}', ""):
            with open(self.local_lock, "w") as handle:
                handle.write(content)
            self.assertFalse(sudosync_core.is_assign_ids_lock_busy(ID_BASE), content)
            self.assertTrue(sudosync_core._acquire_assign_ids_lock(base_path=ID_BASE), content)
            sudosync_core._release_assign_ids_lock(base_path=ID_BASE)

    def test_rollback_refuses_while_another_kodi_assigns(self):
        self.vfs.files[NFO] = ORIGINAL_NFO
        result = self._assign(NFO)
        sudosync_core._write_vfs_json(
            ID_NAS_LOCK, {"locked": True, "timestamp": time.time(), "pid": 1, "client_id": "other-kodi"})
        with self.assertRaises(RuntimeError) as raised:
            sudosync_core.rollback_sudosync_ids(result["manifest_path"])
        self.assertEqual(str(raised.exception), tr(32142))
        # Nothing was touched: the .nfo still carries the ID, the other Kodi keeps its lock.
        self.assertIn(b'type="kodibridge"', self.vfs.files[NFO])
        self.assertTrue(self.vfs.exists(ID_NAS_LOCK))
        self.assertFalse(os.path.exists(self.local_lock))

        self.vfs.delete(ID_NAS_LOCK)  # the other Kodi is done
        rollback = sudosync_core.rollback_sudosync_ids(result["manifest_path"])
        self.assertEqual((rollback["rolled_back"], rollback["errors"]), (1, 0))
        self.assertEqual(self.vfs.files[NFO], ORIGINAL_NFO)

    def test_rollback_holds_the_assignment_lock(self):
        # Until 2.5.0 the rollback renamed .nfo files with no lock, so it could
        # interleave with an assignment running in this or another Kodi.
        self.vfs.files[NFO] = ORIGINAL_NFO
        result = self._assign(NFO)
        during = {}
        restore_original = sudosync_core._safe_restore_modified_nfo

        def restore(bak_path, target_path):
            during["busy"] = sudosync_core.is_assign_ids_lock_busy(ID_BASE)
            during["nas_owner"] = sudosync_core._read_vfs_json(ID_NAS_LOCK).get("client_id")
            return restore_original(bak_path, target_path)

        with patch.object(sudosync_core, "_safe_restore_modified_nfo", side_effect=restore):
            rollback = sudosync_core.rollback_sudosync_ids(result["manifest_path"])
        self.assertEqual((rollback["rolled_back"], rollback["errors"]), (1, 0))
        self.assertTrue(during["busy"])
        self.assertEqual(during["nas_owner"], "this-kodi")
        self.assertFalse(sudosync_core._ASSIGN_IDS_LOCK_HELD)
        self.assertFalse(self.vfs.exists(ID_NAS_LOCK))
        self.assertFalse(os.path.exists(self.local_lock))

    def test_record_is_on_disk_before_the_nfo_changes(self):
        # Until 2.5.0 the rollback record was written after the change: a Kodi
        # stopped in between left an .nfo with a new ID and nothing to roll back.
        self.vfs.files[NFO] = ORIGINAL_NFO
        seen = []

        def on_rename(src, dst):
            if dst == NFO + ".bak":
                seen.append(self._manifest()["modified"])

        self.vfs.on_rename = on_rename
        result = self._assign(NFO)
        self.assertEqual(result["movies"], 1)
        # When the original .nfo was moved away, the disk already knew how to put it back.
        self.assertEqual(len(seen), 1)
        record = seen[0][0]
        self.assertEqual((record["file"], record["backup"], record["state"]), (NFO, NFO + ".bak", "pending"))
        self.assertEqual(self._manifest()["modified"][0]["state"], "done")

    def test_assignment_stopped_between_the_renames_is_rolled_back(self):
        self.vfs.files[NFO] = ORIGINAL_NFO

        def on_rename(src, dst):
            if src == NFO + ".new":
                raise RuntimeError("Kodi was stopped")

        self.vfs.on_rename = on_rename
        self.assertEqual(self._assign(NFO)["movies"], 0)
        # No .nfo, the original in the backup, the record written before the change.
        self.assertFalse(self.vfs.exists(NFO))
        self.assertEqual(self.vfs.files[NFO + ".bak"], ORIGINAL_NFO)
        self.assertEqual(self._manifest()["modified"][0]["state"], "pending")

        rollback = sudosync_core.rollback_sudosync_ids(self.manifest_path)
        self.assertEqual((rollback["rolled_back"], rollback["errors"]), (1, 0))
        self.assertEqual(self.vfs.files[NFO], ORIGINAL_NFO)
        self.assertFalse(self.vfs.exists(NFO + ".bak"))

    def test_existing_backup_is_kept(self):
        # Until 2.5.0 the assignment deleted an .nfo.bak found next to the .nfo.
        user_backup = b"<movie><title>Starsza kopia uzytkownika</title></movie>"
        self.vfs.files[NFO] = ORIGINAL_NFO
        self.vfs.files[NFO + ".bak"] = user_backup
        result = self._assign(NFO)
        self.assertEqual(result["movies"], 1)
        self.assertEqual(self.vfs.files[NFO + ".bak"], user_backup)
        made = [path for path in self.vfs.files if path.startswith(NFO + ".assign-")]
        self.assertEqual(len(made), 1)
        self.assertEqual(self.vfs.files[made[0]], ORIGINAL_NFO)

        rollback = sudosync_core.rollback_sudosync_ids(result["manifest_path"])
        self.assertEqual((rollback["rolled_back"], rollback["errors"]), (1, 0))
        self.assertEqual(self.vfs.files[NFO], ORIGINAL_NFO)
        self.assertEqual(self.vfs.files[NFO + ".bak"], user_backup)

    def test_created_nfo_is_recorded_before_it_is_written(self):
        seen = []
        write_original = sudosync_core._write_vfs_bytes

        def write(path, payload):
            if path == CREATED_NFO:
                seen.append(self._manifest()["modified"])
            return write_original(path, payload)

        with patch.object(sudosync_core, "_write_vfs_bytes", side_effect=write):
            result = self._assign(CREATED_NFO)
        self.assertEqual(result["movies"], 1)
        record = seen[0][0]
        self.assertEqual((record["file"], record["action"], record["state"]), (CREATED_NFO, "created", "pending"))

    def test_created_nfo_that_was_never_written(self):
        write_original = sudosync_core._write_vfs_bytes

        def write(path, payload):
            if path == CREATED_NFO:
                raise IOError("share offline")
            return write_original(path, payload)

        with patch.object(sudosync_core, "_write_vfs_bytes", side_effect=write):
            result = self._assign(CREATED_NFO)
        # The write failed: the report keeps the pending record (a rollback decides by the file
        # itself) and lists the error.
        self.assertEqual(result["movies"], 0)
        manifest = self._manifest()
        self.assertEqual((len(manifest["modified"]), manifest["modified"][0]["state"]), (1, "pending"))
        self.assertEqual(len(manifest["errors"]), 1)

        # Until 2.5.0 the rollback reported a created file that was never written as an error.
        rollback = sudosync_core.rollback_sudosync_ids(result["manifest_path"])
        self.assertEqual((rollback["rolled_back"], rollback["already_rolled_back"], rollback["errors"]), (0, 1, 0))

    def test_rollback_dialog_explains_a_running_assignment(self):
        dialog = MagicMock()
        with patch.object(sudosync_core, "latest_rollback_manifests",
                          return_value=[("assign", self.manifest_path, "2026-12-19T10:00:00.000Z")]), \
                patch.object(sudosync_core, "is_assign_ids_lock_busy", return_value=True), \
                patch.object(sudosync_core, "rollback_sudosync_ids") as rollback, \
                patch.object(default_module.xbmcgui, "Dialog", return_value=dialog):
            default_module.rollback_ids_dialog()
        # Asked before the confirmation, not after it with an error.
        rollback.assert_not_called()
        dialog.yesno.assert_not_called()
        dialog.ok.assert_called_once()
        self.assertEqual(dialog.ok.call_args[0][1], default_module.tr(32142))


class TestAddonUpdater(unittest.TestCase):
    """The self-update on a real folder: what it installs and what it leaves for a failed start."""

    NAME = "kodibridge-by-sudoizm-2.1.0.zip"

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addon_dir = os.path.join(self.tmp, "addons", "service.sudosync")
        self.backup_dir = self.addon_dir + sudosync_core.ADDON_UPDATE_BACKUP_SUFFIX
        self._write_files(self.addon_dir, {
            "addon.xml": b'<addon id="service.sudosync" version="2.0.0"></addon>',
            "old.py": b"OLD = 1\n",
        })
        addon = MagicMock()
        addon.getAddonInfo.return_value = self.addon_dir
        for patcher in (
            patch.object(sudosync_core.xbmcaddon, "Addon", return_value=addon),
            patch.object(sudosync_core.xbmcvfs, "translatePath", side_effect=self._translate),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _translate(self, path):
        return os.path.join(self.tmp, "packages") if path == "special://home/addons/packages/" else path

    @staticmethod
    def _write_files(folder, files):
        for name, payload in files.items():
            path = os.path.join(folder, *name.split("/"))
            if not os.path.isdir(os.path.dirname(path)):
                os.makedirs(os.path.dirname(path))
            with open(path, "wb") as handle:
                handle.write(payload)

    def _read(self, folder, name):
        with open(os.path.join(folder, *name.split("/")), "rb") as handle:
            return handle.read()

    def _package(self, files, version="2.1.0"):
        """A real package in the released layout: service.sudosync/ at the root."""
        entries = {"service.sudosync/addon.xml": ('<addon id="service.sudosync" version="%s"></addon>' % version).encode("utf-8")}
        entries.update({"service.sudosync/" + name: payload for name, payload in files.items()})
        path = os.path.join(self.tmp, self.NAME)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, payload in entries.items():
                archive.writestr(name, payload)
        return path

    @staticmethod
    def _response(payload):
        response = MagicMock()
        response.read.side_effect = [payload, b""]
        response.__enter__.return_value = response
        response.__exit__.return_value = False
        return response

    def test_package_with_a_broken_python_file_is_rejected(self):
        # Until 2.5.0 the package was installed and the add-on could not start afterwards.
        good = {"resources/lib/new.py": b"# -*- coding: utf-8 -*-\nTEKST = \"Za\xc5\xbc\xc3\xb3\xc5\x82\xc4\x87\"\n"}
        self.assertEqual(sudosync_core._validate_addon_zip_package(self._package(good), "2.1.0"), "2.1.0")
        for label, source in (("syntax", b"def broken(:\n    pass\n"), ("null bytes", b"x = 1\x00")):
            path = self._package({"service.py": source})
            with self.assertRaises(ValueError) as raised:
                sudosync_core._validate_addon_zip_package(path, "2.1.0")
            self.assertTrue(
                str(raised.exception).startswith(tr(32383, "service.sudosync/service.py", "").rstrip()), label)
        self.assertEqual(self._read(self.addon_dir, "old.py"), b"OLD = 1\n")

    def test_install_replaces_the_files_and_keeps_the_previous_version(self):
        package = self._package({"service.py": b"NEW = 1\n", "resources/lib/new.py": b"x = 1\n"})
        result = sudosync_core._extract_and_swap_addon(package, "2.1.0", "test", show_dialogs=False)
        self.assertTrue(result["installed"])
        self.assertEqual(self._read(self.addon_dir, "service.py"), b"NEW = 1\n")
        self.assertEqual(self._read(self.addon_dir, "resources/lib/new.py"), b"x = 1\n")
        self.assertFalse(os.path.exists(os.path.join(self.addon_dir, "old.py")))
        self.assertFalse(os.path.exists(self.addon_dir + ".__sudosync_update__"))

        # Until 2.5.0 the previous version was deleted right after the swap. Now it waits aside,
        # and without addon.xml Kodi does not take its folder for a second copy of the add-on.
        self.assertEqual(self._read(self.backup_dir, "old.py"), b"OLD = 1\n")
        self.assertFalse(os.path.exists(os.path.join(self.backup_dir, "addon.xml")))
        self.assertIn(b'version="2.0.0"', self._read(self.backup_dir, "addon.xml.previous"))

        # The service deletes it once this version has started.
        self.assertTrue(sudosync_core.remove_addon_update_backup())
        self.assertFalse(os.path.exists(self.backup_dir))
        self.assertFalse(sudosync_core.remove_addon_update_backup())
        self.assertTrue(os.path.isdir(self.addon_dir))

    def test_failed_swap_restores_the_previous_version(self):
        package = self._package({"service.py": b"NEW = 1\n"})
        rename_original = os.rename

        def rename(source, target):
            if os.path.basename(source) == "service.sudosync.__sudosync_update__":
                raise OSError("drive busy")
            return rename_original(source, target)

        with patch("os.rename", side_effect=rename):
            with self.assertRaises(OSError):
                sudosync_core._extract_and_swap_addon(package, "2.1.0", "test", show_dialogs=False)
        self.assertEqual(self._read(self.addon_dir, "old.py"), b"OLD = 1\n")
        self.assertIn(b'version="2.0.0"', self._read(self.addon_dir, "addon.xml"))
        self.assertFalse(os.path.exists(self.backup_dir))
        self.assertFalse(os.path.exists(self.addon_dir + ".__sudosync_update__"))

    def test_min_addon_version_is_not_raised_at_install(self):
        # Until 2.5.0 the minimum on the share was raised right after the swap: every other Kodi was
        # asked to install the new version before this Kodi had started it.
        package = self._package({"service.py": b"NEW = 1\n"})
        with patch.object(bootstrap, "update_network_min_version") as raise_min, \
                patch.object(sudosync_core, "addon_settings", return_value={"base_path": ID_BASE}):
            sudosync_core._extract_and_swap_addon(package, "2.1.0", "test", show_dialogs=False)
        raise_min.assert_not_called()

    def test_sidecar_file_gives_the_digest_and_the_package_is_installed(self):
        package = self._package({"service.py": b"NEW = 1\n"})
        with open(package, "rb") as handle:
            data = handle.read()
        digest = hashlib.sha256(data).hexdigest()
        url = "https://github.com/BreakTechEu/KodiBridge-by-Sudoizm/releases/download/2.1.0/" + self.NAME
        sidecar = self._response("{}  {}".format(digest, self.NAME).encode("ascii"))
        info = {"available": True, "version": "2.1.0", "filename": self.NAME, "download_url": url,
                "sha256": "", "sha256_url": url + ".sha256", "current_version": "2.0.0"}
        with patch("urllib.request.urlopen", side_effect=[sidecar, self._response(data)]) as urlopen, \
                patch.object(sudosync_core.xbmcgui, "Dialog") as dialog:
            result = sudosync_core.install_github_update(update_info=info, show_dialogs=False, timeout=7)
        self.assertTrue(result["installed"])
        self.assertEqual([call.args[0].full_url for call in urlopen.call_args_list], [url + ".sha256", url])
        self.assertEqual({call.kwargs.get("timeout") for call in urlopen.call_args_list}, {7})
        dialog.yesno.assert_not_called()
        # The whole way: sidecar, download, digest, validation with the Python check, real swap.
        self.assertEqual(self._read(self.addon_dir, "service.py"), b"NEW = 1\n")
        self.assertTrue(os.path.isdir(self.backup_dir))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "packages", self.NAME + ".part")))

    def test_package_that_does_not_match_the_sidecar_is_not_installed(self):
        package = self._package({"service.py": b"NEW = 1\n"})
        with open(package, "rb") as handle:
            data = handle.read()
        url = "https://github.com/BreakTechEu/KodiBridge-by-Sudoizm/releases/download/2.1.0/" + self.NAME
        sidecar = self._response(("{}  {}".format("ab" * 32, self.NAME)).encode("ascii"))
        info = {"available": True, "version": "2.1.0", "filename": self.NAME, "download_url": url,
                "sha256_url": url + ".sha256"}
        with patch("urllib.request.urlopen", side_effect=[sidecar, self._response(data)]), \
                patch.object(sudosync_core.xbmcgui, "Dialog"):
            with self.assertRaises(ValueError):
                sudosync_core.install_github_update(update_info=info, show_dialogs=False)
        self.assertEqual(self._read(self.addon_dir, "old.py"), b"OLD = 1\n")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "packages", self.NAME)))

    def test_expected_digest_fails_closed(self):
        fetch = sudosync_core._fetch_expected_sha256
        self.assertEqual(fetch({"sha256": "cd" * 32}, self.NAME, 5), "cd" * 32)
        with patch("urllib.request.urlopen") as urlopen:
            with self.assertRaises(ValueError):
                # Only HTTPS: the digest decides what gets installed.
                fetch({"sha256_url": "http://example.com/" + self.NAME + ".sha256"}, self.NAME, 5)
        urlopen.assert_not_called()
        for payload in (("ab" * 32 + "  other.zip").encode("ascii"), b""):
            with patch("urllib.request.urlopen", return_value=self._response(payload)):
                with self.assertRaises(ValueError):
                    # The sidecar names another file, or is empty.
                    fetch({"sha256_url": "https://example.com/x.sha256"}, self.NAME, 5)
        with patch("urllib.request.urlopen", side_effect=IOError("offline")):
            with self.assertRaises(IOError):
                fetch({"sha256_url": "https://example.com/x.sha256"}, self.NAME, 5)

    def test_replace_is_retried_while_the_file_is_busy(self):
        source, target = os.path.join(self.tmp, "a.json"), os.path.join(self.tmp, "b.json")
        replace_original = os.replace
        attempts = []

        def replace(src, dst):
            attempts.append(src)
            if len(attempts) < 3:
                raise OSError("access denied")
            return replace_original(src, dst)

        self._write_files(self.tmp, {"a.json": b"new", "b.json": b"old"})
        with patch("os.replace", side_effect=replace), patch.object(sudosync_core.xbmc, "sleep") as sleep:
            sudosync_core._replace_with_retry(source, target, attempts=5, delay_ms=10)
        self.assertEqual(len(attempts), 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [10, 20])
        self.assertEqual(self._read(self.tmp, "b.json"), b"new")

        with patch("os.replace", side_effect=OSError("access denied")) as replace, \
                patch.object(sudosync_core.xbmc, "sleep") as sleep:
            with self.assertRaises(OSError):
                sudosync_core._replace_with_retry(source, target, attempts=3, delay_ms=1)
        self.assertEqual(replace.call_count, 3)
        self.assertEqual(sleep.call_count, 2)


CFG_BASE = "smb://nas/Wideo/.KodiBridge"
CFG_LOCK_DIR = CFG_BASE + "/system/config.json.lockdir"
CFG_LOCK_INFO = CFG_LOCK_DIR + "/lock_info.json"


class TestSharedConfigLock(unittest.TestCase):
    """The lock folder of system/config.json when Kodi answers "created" for a folder that already exists."""

    def setUp(self):
        self.state = {"holder": None, "intruder": False, "release_after": 0, "sleeps": 0}
        self.config_writes = []
        for patcher in (
            patch.object(sudosync_core, "addon_settings", return_value={"base_path": CFG_BASE}),
            patch.object(sudosync_core, "ensure_remote_layout"),
            patch.object(sudosync_core, "get_or_create_client_id", return_value="this-kodi"),
            patch.object(sudosync_core, "_vfs_exists", side_effect=self._exists),
            patch.object(sudosync_core, "_vfs_mkdirs", side_effect=self._mkdirs),
            patch.object(sudosync_core, "_vfs_delete", side_effect=self._delete),
            patch.object(sudosync_core, "_vfs_rmdir", return_value=True),
            patch.object(sudosync_core, "_write_vfs_bytes", side_effect=self._write_token),
            patch.object(sudosync_core, "_read_vfs_json", side_effect=self._read),
            patch.object(sudosync_core, "_write_vfs_json",
                         side_effect=lambda path, data: self.config_writes.append(data)),
            patch.object(sudosync_core.xbmc, "sleep", side_effect=self._slept),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _exists(self, path):
        if path in (CFG_LOCK_DIR, CFG_LOCK_INFO):
            return self.state["holder"] is not None
        return True  # the system folder and the configuration exist

    def _mkdirs(self, path):
        # xbmcvfs.mkdirs answers True also when the folder exists.
        if self.state["holder"] is None:
            self.state["holder"] = "this-kodi"
        return True

    def _write_token(self, path, payload):
        self.assertEqual(path, CFG_LOCK_INFO)
        self.state["holder"] = json.loads(payload)["client_id"]
        if self.state["intruder"]:
            # The other Kodi created the folder in the same moment and writes its token after ours.
            self.state["intruder"] = False
            self.state["holder"] = "other-kodi"
            self.state["release_after"] = 2

    def _read(self, path):
        if path == CFG_LOCK_INFO:
            return {"client_id": self.state["holder"], "timestamp": time.time()} if self.state["holder"] else None
        return {"initialization": {"completed": True}}

    def _delete(self, path):
        self.state["holder"] = None
        return True

    def _slept(self, milliseconds):
        self.state["sleeps"] += 1
        if self.state["release_after"] and self.state["sleeps"] >= self.state["release_after"]:
            self.state["holder"] = None
            self.state["release_after"] = 0

    def _run(self):
        holders = []

        def mutator(data):
            holders.append(self.state["holder"])
            data["touched"] = True
            return True

        path = sudosync_core.update_shared_config(mutator, CFG_BASE)
        self.assertEqual(path, CFG_BASE + "/system/config.json")
        return holders

    def test_kodi_that_lost_the_folder_creation_waits_for_the_winner(self):
        # Until 2.5.0 both Kodis held the lock on SMB and NFS and the later write
        # of system/config.json replaced what the other had just stored.
        self.state["intruder"] = True
        holders = self._run()
        self.assertEqual(holders, ["this-kodi"])
        self.assertEqual(len(self.config_writes), 1)
        self.assertIsNone(self.state["holder"])

    def test_only_the_pause_is_added_when_nobody_else_is_there(self):
        self.assertEqual(self._run(), ["this-kodi"])
        self.assertEqual(self.state["sleeps"], 1)
        self.assertIsNone(self.state["holder"])

    def test_exclusive_create_does_not_pause(self):
        # A Windows UNC path refuses an existing folder at the create itself: nothing to confirm.
        with patch.object(sudosync_core, "_vfs_mkdir_atomic", return_value=(True, True)):
            self.assertEqual(self._run(), ["this-kodi"])
        self.assertEqual(self.state["sleeps"], 0)
        self.assertIsNone(self.state["holder"])


class TestStatusJsonWriters(unittest.TestCase):
    """status.json is written by the service and by the settings script, each from its own thread."""

    def setUp(self):
        self.profile = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.profile, True)
        for patcher in (
            patch.object(sudosync_core, "_addon_profile_path", return_value=self.profile),
            patch.object(sudosync_core, "addon_settings",
                         return_value={"base_path": ID_BASE, "client_name": "Salon", "check_updates": True}),
            patch.object(sudosync_core, "get_or_create_client_id", return_value="client-A"),
            patch.object(sudosync_core, "get_kodi_info", return_value={"version": "21.0"}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _status(self):
        with open(os.path.join(self.profile, "status.json"), "r", encoding="utf-8") as handle:
            return json.load(handle)

    def test_writers_do_not_read_and_write_at_the_same_time(self):
        # Until 2.5.0 every writer read the file, changed it and wrote it back with no lock:
        # the later write silently dropped what the other had just stored.
        active, overlaps = [], []
        read_original = sudosync_core.read_local_status

        def slow_read():
            active.append(1)
            try:
                time.sleep(0.01)
                if len(active) > 1:
                    overlaps.append(len(active))
                return read_original()
            finally:
                active.pop()

        writers = [
            lambda: sudosync_core.update_local_status_from_v2(v2_result={"status": "committed", "applied_count": 1}),
            lambda: sudosync_core.record_github_update_check({"available": False}, now_epoch=1000.0),
            lambda: sudosync_core.record_kodibridge_id_coverage({"missing": 1}),
        ] * 2
        with patch.object(sudosync_core, "read_local_status", side_effect=slow_read):
            threads = [threading.Thread(target=writer) for writer in writers]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(10)
        self.assertEqual(overlaps, [])
        status = self._status()
        self.assertEqual(status["last_live_applied_items"], 1)
        self.assertEqual(status["last_github_update_check_epoch"], 1000.0)
        self.assertEqual(status["kodibridge_id_coverage"]["missing"], 1)

    def test_declined_update_keeps_what_the_service_stored_meanwhile(self):
        def check():
            # While GitHub answers, the service stores the result of its cycle.
            sudosync_core.record_kodibridge_id_coverage({"missing": 1})
            return {"available": True, "version": "2.5.0", "current_version": "2.4.10"}

        dialog = MagicMock()
        dialog.yesno.return_value = False
        with patch.object(sudosync_core, "find_github_update", side_effect=check), \
                patch.object(sudosync_core.xbmcgui, "Dialog", return_value=dialog):
            result = sudosync_core.maybe_check_github_update_daily(now_epoch=1800000000.0)
        self.assertTrue(result["declined"])
        status = self._status()
        self.assertEqual(status["last_declined_github_version"], "2.5.0")
        self.assertEqual(status["last_github_update_check_epoch"], 1800000000.0)
        self.assertEqual(status["last_github_update_result"]["version"], "2.5.0")
        self.assertEqual(status["kodibridge_id_coverage"]["missing"], 1)

    def test_update_dialog_of_the_settings_script_records_the_check(self):
        found = {"available": False, "version": "2.4.10", "current_version": "2.4.10"}
        with patch.object(default_module, "find_github_update", return_value=found), \
                patch.object(default_module.xbmcgui, "Dialog") as dialog:
            default_module.update_dialog()
        dialog.return_value.yesno.assert_not_called()
        self.assertEqual(self._status()["last_github_update_result"], {
            "available": False, "version": "2.4.10", "current_version": "2.4.10", "error": "",
        })

    def test_unchanged_coverage_is_not_written(self):
        self.assertTrue(sudosync_core.record_kodibridge_id_coverage({"missing": 1}))
        self.assertFalse(sudosync_core.record_kodibridge_id_coverage({"missing": 1}))
        self.assertEqual(sudosync_core.record_kodibridge_id_coverage(None), False)


class TestLibraryReadTwice(unittest.TestCase):
    """A library changed while it is read can hand out one record twice with the total unchanged."""

    @staticmethod
    def _adapter(handler):
        def transport(payload):
            request = json.loads(payload)
            return json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": handler(request)})
        return KodiJsonRpcAdapter(transport, page_size=2)

    def test_movie_read_twice_is_refused(self):
        # One movie was removed and another added during the read: the second page starts one record earlier.
        def handler(request):
            start = request["params"]["limits"]["start"]
            page = {0: [1, 2], 2: [2, 3], 4: [4]}[start]
            return {"movies": [{"movieid": movie_id} for movie_id in page],
                    "limits": {"start": start, "end": start + 2, "total": 4}}

        with self.assertRaises(LibraryChangedError):
            self._adapter(handler).get_movies()

    def test_episode_read_twice_is_refused(self):
        def handler(request):
            start = request["params"]["limits"]["start"]
            page = {0: [7, 9], 2: [9, 11]}[start]
            return {"episodes": [{"episodeid": episode_id} for episode_id in page],
                    "limits": {"start": start, "end": start + 2, "total": 4}}

        with self.assertRaises(LibraryChangedError):
            self._adapter(handler).get_episodes()

    def test_same_record_ids_in_different_collections_do_not_count(self):
        def handler(request):
            key = "movies" if request["method"] == "VideoLibrary.GetMovies" else "episodes"
            id_key = "movieid" if key == "movies" else "episodeid"
            return {key: [{id_key: 5}], "limits": {"start": 0, "end": 1, "total": 1}}

        adapter = self._adapter(handler)
        self.assertEqual([movie["movieid"] for movie in adapter.get_movies()], [5])
        self.assertEqual([episode["episodeid"] for episode in adapter.get_episodes()], [5])


class TestSettingsAndDialogs(unittest.TestCase):
    def test_settings_that_did_nothing_are_gone(self):
        # "Show notifications" described a toast removed in 2.4.3; auto_install_updates has no setting at all.
        settings_xml = open(os.path.join(REPO_ROOT, "service.sudosync", "resources", "settings.xml"),
                            "r", encoding="utf-8").read()
        self.assertNotIn('id="notifications"', settings_xml)
        addon = MagicMock()
        addon.getSetting.side_effect = lambda key: {"client_name": "Salon"}.get(key, "")
        with patch.object(sudosync_core.xbmcaddon, "Addon", return_value=addon):
            settings = sudosync_core.addon_settings()
        self.assertNotIn("notifications", settings)
        self.assertNotIn("auto_install_updates", settings)
        self.assertTrue(settings["check_updates"])

    def test_version_guard_dialog_does_not_show_share_credentials(self):
        # The user picked a ZIP on the share; the path carries the login and the password.
        secret = "kodi:Tajne-Haslo"
        cfg = {"schema_version": 1, "configuration": {"completed": True},
               "network_settings": {"sudosync_id_enabled": False, "sudosync_id_prefix": "", "min_addon_version": "2.1.0"}}
        dialog = MagicMock()
        dialog.yesno.side_effect = [False, True]
        dialog.browse.return_value = "smb://" + secret + "@192.0.2.10/Wideo/update.zip"
        with patch.object(bootstrap, "_get_local_addon_version", return_value="2.0.0"), \
                patch.object(bootstrap.xbmcgui, "Dialog", return_value=dialog), \
                patch.object(sudosync_core, "install_update_from_zip_path",
                             side_effect=IOError("Cannot copy smb://" + secret + "@192.0.2.10/Wideo/update.zip")):
            allowed = bootstrap.enforce_network_version_guard(CFG_BASE + "/", cfg)
        self.assertFalse(allowed)
        shown = [call.args for call in dialog.ok.call_args_list]
        self.assertEqual(len(shown), 2)
        for title, message in shown:
            self.assertNotIn(secret, message)
            self.assertNotIn("Tajne-Haslo", message)

    def test_read_write_test_message_does_not_show_share_credentials(self):
        share = "smb://kodi:Tajne-Haslo@192.0.2.10/Wideo/.KodiBridge/"
        with patch.object(bootstrap, "_bootstrap_win_unc", return_value=None), \
                patch.object(bootstrap, "_b_exists", return_value=True), \
                patch.object(bootstrap.xbmcvfs, "File", side_effect=OSError(share + " is offline")):
            ok, message = bootstrap.test_vfs_rw(share)
        self.assertFalse(ok)
        self.assertIn("is offline", message)
        self.assertNotIn("Tajne-Haslo", message)
        self.assertNotIn("kodi", message)


CLIENT_UUID = "12345678-1234-4234-8234-123456789012"


def _conflicting_imdb_library(request):
    # A changed scraper left the old number in imdbnumber; uniqueid has the new one.
    return {"movies": [{"movieid": 5, "label": "Film", "title": "Film",
                        "file": "smb://kodi:Tajne-Haslo@192.0.2.10/Media/Film.mkv",
                        "uniqueid": {"imdb": "tt111", "tmdb": 42}, "imdbnumber": "tt222", "playcount": 1}],
            "limits": {"start": 0, "end": 1, "total": 1}}


class TestUnreadableRecord(unittest.TestCase):
    """One library record that cannot be read must not stop the whole library."""

    @staticmethod
    def _adapter(nfo_reader):
        def transport(payload):
            request = json.loads(payload)
            return json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": _conflicting_imdb_library(request)})
        return KodiJsonRpcAdapter(transport, nfo_reader=nfo_reader)

    def test_conflicting_imdb_numbers_do_not_stop_the_snapshot(self):
        # The adapter already kept the value of uniqueid, but left imdbnumber on the
        # record: until 2.5.0 the snapshot builder then refused the whole library.
        for nfo_reader in (None, lambda path, max_bytes: None):
            movies = self._adapter(nfo_reader).get_movies()
            self.assertNotIn("imdbnumber", movies[0])
            snapshot = build_snapshot(movies, [], CLIENT_UUID, "Living Room")
            self.assertEqual(snapshot["movies"][0]["ids"]["imdb"], "tt111")

    def test_imdbnumber_still_completes_a_missing_uniqueid(self):
        def transport(payload):
            request = json.loads(payload)
            result = _conflicting_imdb_library(request)
            result["movies"][0].pop("uniqueid")
            return json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result})

        movies = KodiJsonRpcAdapter(transport).get_movies()
        snapshot = build_snapshot(movies, [], CLIENT_UUID, "Living Room")
        self.assertEqual(snapshot["movies"][0]["ids"]["imdb"], "tt222")

    def test_error_names_the_record_without_its_path(self):
        movie = dict(_conflicting_imdb_library(None)["movies"][0], uniqueid={"tmdb": 42}, userrating=11)
        with self.assertRaises(SnapshotBuildError) as raised:
            build_snapshot([movie], [], CLIENT_UUID, "Living Room")
        self.assertEqual(str(raised.exception), "userrating must be empty or an integer from 1 to 10 (movie 5 'Film')")


PEER_B = "22345678-1234-4234-8234-123456789012"
SHARED = "smb://nas/Media/.KodiBridge"


class TwoMoviesKodi(object):
    """A Kodi with two movies; the write to one of them can be made to fail."""

    def __init__(self, playcounts):
        self.playcounts = dict(playcounts)
        self.playing = False
        self.fail_movie_id = None
        self.writes = []

    def _item(self, movie_id, imdb):
        return {"movieid": movie_id, "title": "Movie " + str(movie_id), "imdbnumber": imdb,
                "uniqueid": {"imdb": imdb}, "playcount": self.playcounts[movie_id], "lastplayed": "",
                "resume": {"position": 0.0, "total": 0.0}, "userrating": 0}

    def is_video_playing(self):
        return self.playing

    def get_movies(self):
        return [self._item(10, "tt0000010"), self._item(20, "tt0000020")]

    def get_episodes(self):
        return []

    def get_movie_details(self, movie_id):
        return next(item for item in self.get_movies() if item["movieid"] == movie_id)

    def get_episode_details(self, episode_id):
        raise AssertionError("no episodes")

    def set_movie_details(self, movie_id, changes):
        if movie_id == self.fail_movie_id:
            raise IOError("Kodi stopped")
        self.writes.append((movie_id, dict(changes)))
        self.playcounts[movie_id] = changes.get("playcount", self.playcounts[movie_id])
        return "OK"

    def set_episode_details(self, episode_id, changes):
        raise AssertionError("no episodes")


class TestRecoveredWritesKeepTheirVersions(unittest.TestCase):
    """A transaction that had to be recovered published nothing: its writes must not come back as fresh local edits."""

    def setUp(self):
        self.backend = InMemorySharedBackend()
        locks = ProcessLocalLockFactory()
        self.kodi_a = TwoMoviesKodi({10: 0, 20: 0})
        self.kodi_b = TwoMoviesKodi({10: 0, 20: 0})
        self.a = build_v2_runtime(self.kodi_a, self.backend, SHARED, locks, CLIENT_UUID, "Salon")
        self.b = build_v2_runtime(self.kodi_b, self.backend, SHARED, locks, PEER_B, "Sypialnia")
        self.assertEqual(self.a.sync_cycle()["status"], "no_changes")
        self.assertEqual(self.b.sync_cycle()["status"], "no_changes")

    def _published(self, runtime, client_id):
        return runtime.catalog.load(client_id)["movies"]

    def test_change_on_another_kodi_made_while_the_transaction_waited_for_recovery_wins(self):
        # The user on B watched both films: playcount 1 and 3, version (1, 1).
        self.kodi_b.playcounts.update({10: 1, 20: 3})
        published = self.b.sync_cycle()
        self.assertEqual((published["status"], published["published_snapshot_path"] is not None), ("no_changes", True))

        # A applies both; Kodi stops at the second write. The transaction needs a recovery.
        self.kodi_a.fail_movie_id = 20
        with self.assertRaisesRegex(TransactionError, "partial write"):
            self.a.sync_cycle()
        self.assertEqual(self.kodi_a.playcounts, {10: 1, 20: 0})

        # Meanwhile the user on B marks the first film as unwatched and B publishes it during playback.
        self.kodi_b.playcounts[10] = 0
        self.kodi_b.playing = True
        self.assertEqual(self.b.publish_local_snapshot()["status"], "published")

        # A recovers and synchronizes.
        self.kodi_a.fail_movie_id = None
        result = self.a.sync_cycle()
        self.assertEqual(result["status"], "committed")
        self.assertEqual(result["recovery"]["status"], "recovered")
        self.assertEqual([entry["kodi_id"] for entry in result["recovery"]["applied"]], [10, 20])
        # Until 2.5.0 A published the recovered playcount 1 as its own edit with a clock newer than B's
        # reset, and B then got the film marked watched again.
        self.assertEqual(self.kodi_a.playcounts, {10: 0, 20: 3})
        versions = {movie["ids"]["imdb"]: movie["versions"]["playcount"] for movie in self._published(self.a, CLIENT_UUID)}
        self.assertEqual(versions["tt0000010"], {"lc": 2, "seq": 2, "client_id": PEER_B})
        self.assertEqual(versions["tt0000020"], {"lc": 1, "seq": 1, "client_id": PEER_B})
        self.kodi_b.playing = False
        self.assertEqual(self.b.sync_cycle()["status"], "no_changes")
        self.assertEqual(self.kodi_b.playcounts, {10: 0, 20: 3})

    def test_recovered_writes_are_not_published_as_local_edits_from_playback_either(self):
        self.kodi_b.playcounts.update({10: 1, 20: 3})
        self.b.sync_cycle()
        self.kodi_a.fail_movie_id = 20
        with self.assertRaises(TransactionError):
            self.a.sync_cycle()
        before = dict(self.backend.files)

        # Until 2.5.0 the playback publish wrote playcount 1 to the share as a fresh edit of A.
        self.kodi_a.playing = True
        result = self.a.publish_local_snapshot()
        self.assertEqual((result["status"], result["reason"]), ("deferred", "recovery_pending"))
        self.assertEqual(self.backend.files, before)

        # After playback the regular cycle recovers the transaction and versions the writes correctly.
        self.kodi_a.playing = False
        self.kodi_a.fail_movie_id = None
        recovered = self.a.sync_cycle()
        # Recovery itself applied what was missing: there is nothing left for the plan.
        self.assertEqual((recovered["status"], recovered["recovery"]["status"]), ("no_changes", "recovered"))
        self.assertIsNotNone(recovered["published_snapshot_path"])
        self.assertEqual(self.kodi_a.playcounts, {10: 1, 20: 3})
        versions = {movie["ids"]["imdb"]: movie["versions"]["playcount"] for movie in self._published(self.a, CLIENT_UUID)}
        self.assertEqual(versions, {
            "tt0000010": {"lc": 1, "seq": 1, "client_id": PEER_B},
            "tt0000020": {"lc": 1, "seq": 1, "client_id": PEER_B},
        })
        # Nothing is pending any more: a later snapshot is not touched by it.
        self.assertEqual(self.a.recovered.pending(), [])

    def test_own_edit_made_after_the_recovery_is_still_a_local_edit(self):
        self.kodi_b.playcounts.update({10: 1, 20: 3})
        self.b.sync_cycle()
        self.kodi_a.fail_movie_id = 20
        with self.assertRaises(TransactionError):
            self.a.sync_cycle()
        self.kodi_a.fail_movie_id = None
        # The user on A watched the first film further before the recovery ran.
        self.kodi_a.playcounts[10] = 5
        result = self.a.sync_cycle()
        self.assertEqual(result["recovery"]["superseded"], [{"type": "movie", "kodi_id": 10, "reason": "changed_after_verification"}])
        versions = {movie["ids"]["imdb"]: movie["versions"]["playcount"] for movie in self._published(self.a, CLIENT_UUID)}
        self.assertEqual(versions["tt0000010"]["client_id"], CLIENT_UUID)
        self.assertGreater(versions["tt0000010"]["lc"], 1)
        self.assertEqual(versions["tt0000020"], {"lc": 1, "seq": 1, "client_id": PEER_B})
        self.assertEqual(self.kodi_a.playcounts, {10: 5, 20: 3})

    def test_journal_and_recovery_report_the_planned_versions(self):
        from resources.lib.sudosync_v2.planning import adopt_recovered_versions
        from resources.lib.sudosync_v2.recovery import RecoveredWrites
        from resources.lib.sudosync_v2.transaction import TransactionRunner
        applied = [{"type": "movie", "kodi_id": 10, "identity": ["imdb:tt0000010"],
                    "changes": {"playcount": 2}, "target_versions": {"playcount": {"lc": 4, "seq": 1, "client_id": PEER_B}}}]
        movie = {"movieid": 10, "imdbnumber": "tt0000010", "uniqueid": {"imdb": "tt0000010"}, "playcount": 2,
                 "lastplayed": "", "resume": {"position": 0.0, "total": 0.0}, "userrating": 0}
        snapshot = build_snapshot([movie], [], CLIENT_UUID, "Salon")
        snapshot["movies"][0]["versions"]["playcount"] = {"lc": 9, "seq": 1, "client_id": CLIENT_UUID}
        self.assertEqual(adopt_recovered_versions(snapshot, applied), 1)
        self.assertEqual(snapshot["movies"][0]["versions"]["playcount"], applied[0]["target_versions"]["playcount"])
        # Adopted once: a second run changes nothing; another film is not found and left alone.
        self.assertEqual(adopt_recovered_versions(snapshot, applied), 0)
        self.assertEqual(adopt_recovered_versions(snapshot, [dict(applied[0], kodi_id=99, identity=["imdb:tt9"])]), 0)
        # A value the user has changed since is not passed off as the recovered write.
        movie["playcount"] = 7
        other = build_snapshot([movie], [], CLIENT_UUID, "Salon")
        self.assertEqual(adopt_recovered_versions(other, applied), 0)

        holder = RecoveredWrites()
        self.assertEqual(holder.pending(), [])
        holder.record({"status": "recovered", "applied": applied})
        holder.record({"status": "clear"})
        self.assertEqual(holder.pending(), applied)
        holder.clear()
        self.assertEqual(holder.pending(), [])

        # The transaction writes the planned versions into its journal.
        plan = {"local_client_id": CLIENT_UUID, "changes": [{
            "type": "movie", "kodi_id": 10, "identity": ["imdb:tt0000010"], "before": {"playcount": 0},
            "changes": {"playcount": 2}, "target_versions": applied[0]["target_versions"]}]}
        item = TransactionRunner._validate_plan(plan, CLIENT_UUID)[0]
        self.assertEqual(item["target_versions"], applied[0]["target_versions"])
        legacy = TransactionRunner._validate_plan({"local_client_id": CLIENT_UUID, "changes": [
            dict(plan["changes"][0], target_versions=None)]}, CLIENT_UUID)[0]
        self.assertEqual(legacy["target_versions"], {})


if __name__ == "__main__":
    unittest.main()
