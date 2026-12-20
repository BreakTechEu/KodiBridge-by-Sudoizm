# -*- coding: utf-8 -*-
# -------------------------------------------------------------------------
# KodiBridge by Sudoizm
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
# -------------------------------------------------------------------------
"""Unit tests for the vetted and hardened 2.5.1 fixes."""
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import zipfile
from unittest.mock import MagicMock, patch

for _name in ("xbmc", "xbmcaddon", "xbmcgui", "xbmcvfs"):
    sys.modules.setdefault(_name, MagicMock())

SERVICE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "service.sudosync"))
if SERVICE_DIR not in sys.path:
    sys.path.insert(0, SERVICE_DIR)

from resources.lib import sudosync_bootstrap, sudosync_core  # noqa: E402
from resources.lib.sudosync_v2 import planning, recovery, snapshot, storage  # noqa: E402
from resources.lib.sudosync_v2.kodi_rpc import KodiJsonRpcAdapter, LibraryChangedError  # noqa: E402
from resources.lib.sudosync_v2.runtime import build_v2_runtime  # noqa: E402
from resources.lib.sudosync_v2.session import SharedOperationCoordinator  # noqa: E402
from resources.lib.sudosync_v2.storage import (  # noqa: E402
    MAX_BYTES_PER_RECORD,
    MAX_DOCUMENT_BYTES,
    MIN_DOCUMENT_BYTES,
    document_limit_bytes,
)

CLIENT_A = "11111111-1111-4111-8111-111111111111"
CLIENT_B = "22222222-2222-4222-8222-222222222222"


class MemoryBackend(object):
    def __init__(self):
        self.files = {}

    def exists(self, path):
        return path in self.files

    def read_text(self, path):
        if path not in self.files:
            raise IOError("missing: " + path)
        return self.files[path]

    def write_text(self, path, text):
        self.files[path] = text
        return True

    def rename(self, source, destination):
        if destination in self.files or source not in self.files:
            return False
        self.files[destination] = self.files.pop(source)
        return True

    def delete(self, path):
        return self.files.pop(path, None) is not None

    def mkdirs(self, _path):
        return True

    def listdir(self, directory):
        prefix = directory.rstrip("/") + "/"
        names = [p[len(prefix):] for p in self.files if p.startswith(prefix) and "/" not in p[len(prefix):]]
        return [], sorted(names)


class DummyLockFactory(object):
    def __call__(self, _path):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class DocumentLimitBytesTests(unittest.TestCase):
    def test_floor_scaling_and_cap(self):
        self.assertEqual(document_limit_bytes(None), MIN_DOCUMENT_BYTES)
        self.assertEqual(document_limit_bytes(0), MIN_DOCUMENT_BYTES)
        self.assertEqual(document_limit_bytes(100), MIN_DOCUMENT_BYTES)
        self.assertEqual(document_limit_bytes(5000), 5000 * MAX_BYTES_PER_RECORD)
        self.assertEqual(document_limit_bytes(100000), MAX_DOCUMENT_BYTES)


class RecoveredVersionsAndPublishDeferTests(unittest.TestCase):
    def test_recovered_writes_keep_source_versions_and_clear_when_unchanged(self):
        backend = MemoryBackend()
        locks = DummyLockFactory()
        kodi = MagicMock()
        kodi.is_video_playing.return_value = False
        kb_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        movie_rec = {
            "movieid": 10,
            "title": "Movie",
            "file": "smb://nas/movies/m.mkv",
            "uniqueid": {"kodibridge": kb_id},
            "playcount": 1,
            "lastplayed": "2026-12-01 20:00:00",
            "resume": {"position": 0.0, "total": 0.0},
            "userrating": 0,
        }
        kodi.get_movies.return_value = [dict(movie_rec)]
        kodi.get_episodes.return_value = []
        kodi.get_movie_details.return_value = dict(movie_rec)
        kodi.set_movie_details.return_value = None

        source_ver = {"lc": 5, "seq": 1, "client_id": CLIENT_B}
        prev_snap = {
            "format": "SudoSync v2 snapshot",
            "schema_version": 1,
            "client": {"id": CLIENT_A, "name": "Salon"},
            "generated_at": "2026-12-01T19:00:00Z",
            "movies": [{
                "type": "movie",
                "ids": {"sudosync": kb_id},
                "state": {"playcount": 0, "lastplayed": "", "resume": {"position": 0.0, "total": 0.0}, "userrating": None},
                "versions": {
                    "playcount": {"lc": 1, "seq": 0, "client_id": CLIENT_A},
                    "lastplayed": {"lc": 1, "seq": 0, "client_id": CLIENT_A},
                    "resume": {"lc": 1, "seq": 0, "client_id": CLIENT_A},
                    "userrating": {"lc": 1, "seq": 0, "client_id": CLIENT_A},
                },
            }],
            "episodes": [],
        }
        # Publish previous snapshot with playcount=1 and source_ver already on NAS
        already_synced_snap = json.loads(json.dumps(prev_snap))
        already_synced_snap["movies"][0]["state"]["playcount"] = 1
        already_synced_snap["movies"][0]["versions"]["playcount"] = dict(source_ver)
        already_synced_snap["movies"][0]["state"]["lastplayed"] = "2026-12-01 20:00:00"
        already_synced_snap["movies"][0]["versions"]["lastplayed"] = {"lc": 5, "seq": 1, "client_id": CLIENT_B}

        rt = build_v2_runtime(kodi, backend, "smb://nas/.KodiBridge", locks, CLIENT_A, "Salon")
        rt.catalog.publish(already_synced_snap)

        session_id = "33333333-3333-4333-8333-333333333333"
        journal = {
            "format": "SudoSync v2 transaction journal",
            "schema_version": 1,
            "session_id": session_id,
            "client_id": CLIENT_A,
            "status": "applying",
            "started_at": "2026-12-01T19:05:00Z",
            "finished_at": "",
            "backup_ref": "smb://nas/.KodiBridge/transactions/backups/backup-" + session_id + ".json",
            "items": [{
                "type": "movie",
                "kodi_id": 10,
                "identity": ["sudosync:" + kb_id],
                "before": {"playcount": 0, "lastplayed": ""},
                "after": {"playcount": 1, "lastplayed": "2026-12-01 20:00:00"},
                "changes": {"playcount": 1, "lastplayed": "2026-12-01 20:00:00"},
                "target_versions": {
                    "playcount": dict(source_ver),
                    "lastplayed": {"lc": 5, "seq": 1, "client_id": CLIENT_B},
                },
                "status": "applying",
            }],
            "error": "",
        }
        rt.transaction_store.persist_journal(journal)
        backend.write_text(
            "smb://nas/.KodiBridge/transactions/active-operation.json",
            json.dumps({
                "format": "SudoSync v2 active operation",
                "schema_version": 1,
                "session_id": session_id,
                "client_id": CLIENT_A,
                "started_at": "2026-12-01T19:05:00Z",
            }),
        )

        # Playback publish defers while own recovery is pending.
        deferred = rt.publish_local_snapshot()
        self.assertEqual(deferred["status"], "deferred")
        self.assertEqual(deferred["reason"], "recovery_pending")

        # Regular sync recovers the transaction, builds candidate with adopted versions,
        # sees NAS snapshot is unchanged, and clears RecoveredWrites!
        res = rt.sync_cycle()
        self.assertEqual(res["status"], "no_changes")
        self.assertEqual(rt.recovered.pending(), [])


class KodiIdentifiersAndPaginationTests(unittest.TestCase):
    def test_conflicting_imdb_keeps_uniqueid_and_pops_imdbnumber(self):
        def fake_rpc(payload):
            req = json.loads(payload)
            return json.dumps({
                "jsonrpc": "2.0",
                "id": req["id"],
                "result": {
                    "limits": {"total": 1},
                    "movies": [{
                        "movieid": 1,
                        "title": "Test",
                        "file": "smb://nas/m.mkv",
                        "uniqueid": {"imdb": "tt1111111"},
                        "imdbnumber": "tt9999999",
                        "playcount": 0,
                        "lastplayed": "",
                        "resume": {"position": 0, "total": 0},
                        "userrating": 0,
                    }],
                },
            })

        adapter = KodiJsonRpcAdapter(fake_rpc)
        movies = adapter.get_movies()
        self.assertEqual(movies[0]["uniqueid"]["imdb"], "tt1111111")
        self.assertNotIn("imdbnumber", movies[0])

    def test_duplicate_id_during_pagination_raises_library_changed(self):
        pages = [
            {"limits": {"total": 2}, "movies": [{"movieid": 1, "title": "A"}]},
            {"limits": {"total": 2}, "movies": [{"movieid": 1, "title": "A"}]},
        ]

        def fake_rpc(payload):
            req = json.loads(payload)
            return json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": pages.pop(0)})

        adapter = KodiJsonRpcAdapter(fake_rpc, page_size=1)
        with self.assertRaises(LibraryChangedError):
            adapter.get_movies()

    def test_snapshot_error_names_record_and_preserves_cause(self):
        bad_movie = {
            "movieid": 42,
            "title": "Secret Film",
            "file": "smb://user:secret@nas/movies/f.mkv",
            "uniqueid": {"imdb": "tt1234567"},
            "playcount": -5,
            "lastplayed": "",
            "resume": {"position": 0, "total": 0},
            "userrating": 0,
        }
        with self.assertRaises(snapshot.SnapshotBuildError) as ctx:
            snapshot.build_snapshot([bad_movie], [], CLIENT_A, "Salon")
        self.assertIn("movie 42 'Secret Film'", str(ctx.exception))
        self.assertNotIn("secret", str(ctx.exception))

        shared_ext = [
            {"movieid": 1, "title": "A", "uniqueid": {"tmdb": "100"}, "playcount": 0, "lastplayed": "", "resume": {}, "userrating": 0},
            {"movieid": 2, "title": "B", "uniqueid": {"tmdb": "100"}, "playcount": 0, "lastplayed": "", "resume": {}, "userrating": 0},
        ]
        with self.assertRaises(snapshot.SnapshotBuildError) as ctx2:
            snapshot.build_snapshot(shared_ext, [], CLIENT_A, "Salon")
        self.assertEqual(ctx2.exception.cause, snapshot.CAUSE_SHARED_EXTERNAL_WITHOUT_ID)


class UpdaterAndStatusLockTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="kb_251_test_")
        self.addCleanup(shutil.rmtree, self.temp_dir, True)

    def test_validate_zip_rejects_syntax_error_py(self):
        zip_path = os.path.join(self.temp_dir, "kodibridge-by-sudoizm-9.9.9.zip")
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("service.sudosync/addon.xml", '<addon id="service.sudosync" version="9.9.9"></addon>')
            zf.writestr("service.sudosync/service.py", "def broken(:\n")
        with self.assertRaises(ValueError):
            sudosync_core._validate_addon_zip_package(zip_path, expected_version="9.9.9")

    def test_extract_and_swap_does_not_raise_min_addon_version(self):
        zip_path = os.path.join(self.temp_dir, "kodibridge-by-sudoizm-2.5.1.zip")
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("service.sudosync/addon.xml", '<addon id="service.sudosync" version="2.5.1"></addon>')
            zf.writestr("service.sudosync/service.py", "x = 1\n")
        addon_dir = os.path.join(self.temp_dir, "addons", "service.sudosync")
        os.makedirs(addon_dir)
        addon_mock = MagicMock()
        addon_mock.getAddonInfo.return_value = addon_dir
        with patch.object(sudosync_core.xbmcaddon, "Addon", return_value=addon_mock), \
                patch.object(sudosync_core.xbmcvfs, "translatePath", side_effect=lambda p: p), \
                patch.object(sudosync_bootstrap, "update_network_min_version") as mock_bump:
            res = sudosync_core._extract_and_swap_addon(zip_path, "2.5.1", "local", show_dialogs=False)
        self.assertTrue(res["installed"])
        mock_bump.assert_not_called()

    def test_status_json_lock_serializes_updates(self):
        with patch.object(sudosync_core, "_addon_profile_path", return_value=self.temp_dir), \
                patch.object(sudosync_core, "addon_settings", return_value={"client_name": "Salon", "base_path": ""}), \
                patch.object(sudosync_core, "get_or_create_client_id", return_value=CLIENT_A):
            sudosync_core.record_github_update_check({"available": True, "version": "2.5.1", "current_version": "2.4.10"})
            sudosync_core.record_kodibridge_id_coverage({"mode": "sudosync", "movie": {"with_id": 1, "total": 1}, "episode": {"with_id": 0, "total": 0}})
            data = sudosync_core.read_local_status()
            self.assertEqual(data["last_github_update_result"]["version"], "2.5.1")
            self.assertEqual(data["kodibridge_id_coverage"]["movie"]["with_id"], 1)

    def test_mask_vfs_credentials_in_bootstrap_rw_error(self):
        with patch.object(sudosync_bootstrap.xbmcvfs, "File", side_effect=IOError("smb://user:secret@192.0.2.10/Share")):
            ok, msg = sudosync_bootstrap.test_vfs_rw("smb://user:secret@192.0.2.10/Share")
        self.assertFalse(ok)
        self.assertNotIn("secret", msg)


class AssignmentLockAndBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="kb_251_assign_")
        self.addCleanup(shutil.rmtree, self.temp_dir, True)

    def test_corrupted_local_assign_lock_is_cleaned_and_acquired(self):
        lock_path = os.path.join(self.temp_dir, "assign_ids.lock")
        with io.open(lock_path, "w", encoding="utf-8") as handle:
            handle.write("{corrupt")
        old = os.path.getmtime(lock_path) - 10.0
        os.utime(lock_path, (old, old))
        sudosync_core._ASSIGN_IDS_LOCK_HELD = False
        try:
            with patch.object(sudosync_core, "_addon_profile_path", return_value=self.temp_dir), \
                    patch.object(sudosync_core, "get_or_create_client_id", return_value=CLIENT_A), \
                    patch.object(sudosync_core, "addon_settings", return_value={"base_path": ""}):
                self.assertTrue(sudosync_core._acquire_assign_ids_lock(base_path=""))
        finally:
            sudosync_core._release_assign_ids_lock(base_path="")

    def test_assign_keeps_existing_bak_and_writes_pending_manifest(self):
        nfo_path = os.path.join(self.temp_dir, "movie.nfo")
        bak_path = nfo_path + ".bak"
        with io.open(nfo_path, "w", encoding="utf-8") as handle:
            handle.write("<movie><title>T</title></movie>\n")
        with io.open(bak_path, "w", encoding="utf-8") as handle:
            handle.write("USER BACKUP")

        def _vfs_write(path, data):
            raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
            with open(path, "wb") as handle:
                handle.write(raw)
            return True

        def _vfs_read(path):
            with open(path, "rb") as handle:
                return handle.read()

        def _vfs_rename(src, dst):
            if os.path.exists(dst):
                return False
            os.replace(src, dst)
            return True

        def _vfs_delete(path):
            if os.path.exists(path):
                os.remove(path)
                return True
            return False

        movies = [{"movieid": 1, "title": "T", "file": os.path.join(self.temp_dir, "movie.mkv"), "ids": {}}]
        sudosync_core._ASSIGN_IDS_LOCK_HELD = False
        with patch.object(sudosync_core, "_addon_profile_path", return_value=self.temp_dir), \
                patch.object(sudosync_core, "get_or_create_client_id", return_value=CLIENT_A), \
                patch.object(sudosync_core, "addon_settings", return_value={"sudosync_id_enabled": True, "base_path": ""}), \
                patch.object(sudosync_core, "collect_library", return_value=(movies, [])), \
                patch.object(sudosync_core, "_find_best_nfo", return_value=(nfo_path, {}, "")), \
                patch.object(sudosync_core, "_vfs_exists", side_effect=os.path.exists), \
                patch.object(sudosync_core, "_read_vfs_all", side_effect=_vfs_read), \
                patch.object(sudosync_core, "_write_vfs_bytes", side_effect=_vfs_write), \
                patch.object(sudosync_core, "_vfs_rename", side_effect=_vfs_rename), \
                patch.object(sudosync_core, "_vfs_delete", side_effect=_vfs_delete), \
                patch.object(sudosync_core, "rpc", return_value={}):
            res = sudosync_core.assign_sudosync_ids(show_notification=False)

        self.assertEqual(res["movies"], 1)
        with io.open(bak_path, "r", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "USER BACKUP")
        numbered_baks = [f for f in os.listdir(self.temp_dir) if ".assign-" in f and f.endswith(".bak")]
        self.assertEqual(len(numbered_baks), 1)
        manifest = sudosync_core._read_local_json(os.path.join(self.temp_dir, "assign_ids_manifest.json"))
        self.assertEqual(manifest["modified"][0]["state"], "done")


if __name__ == "__main__":
    unittest.main()
