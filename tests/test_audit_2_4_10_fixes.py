# -*- coding: utf-8 -*-
# -------------------------------------------------------------------------
# KodiBridge by Sudoizm
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
# -------------------------------------------------------------------------
"""Regression tests for the 2.4.10 code-review fixes and optimizations."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from copy import deepcopy
from unittest.mock import MagicMock, patch

for _name in ("xbmc", "xbmcaddon", "xbmcgui", "xbmcvfs"):
    sys.modules.setdefault(_name, MagicMock())

SERVICE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "service.sudosync"))
if SERVICE_DIR not in sys.path:
    sys.path.insert(0, SERVICE_DIR)

import default as default_module  # noqa: E402
import service as sudosync_service  # noqa: E402
from resources.lib import sudosync_bootstrap as bootstrap  # noqa: E402
from resources.lib import sudosync_core  # noqa: E402
from resources.lib import sudosync_i18n  # noqa: E402
from resources.lib.sudosync_v2.engine import SyncEngine  # noqa: E402
from resources.lib.sudosync_v2.kodi_rpc import KodiJsonRpcAdapter, OperationAborted  # noqa: E402
from resources.lib.sudosync_v2.kodi_vfs import KodiVFSBackend, KodiVFSMetadataReader  # noqa: E402
from resources.lib.sudosync_v2.recovery import RecoveryRunner  # noqa: E402
from resources.lib.sudosync_v2.runtime import V2RuntimeComponents, V2ServiceRuntime, build_v2_runtime  # noqa: E402
from resources.lib.sudosync_v2.snapshot import build_snapshot, item_place  # noqa: E402
from resources.lib.sudosync_v2.transaction import TransactionRunner  # noqa: E402
from tests.test_sudosync_v2_recovery import Coordinator as RecoveryCoordinator, Kodi as RecoveryKodi, journal as make_journal  # noqa: E402
from tests.test_sudosync_v2_runtime import InMemorySharedBackend, Lock as NoopLock  # noqa: E402


CLIENT_A = "12345678-1234-4234-8234-123456789012"
CLIENT_B = "22345678-1234-4234-8234-123456789012"
SESSION_ID = "32345678-1234-4234-8234-123456789012"


class RecoveryRolledBackItemTests(unittest.TestCase):
    def test_aborted_journal_with_rolled_back_items_releases_marker(self):
        coordinator = RecoveryCoordinator()
        kodi = RecoveryKodi(playcount=0)
        stored = make_journal(status="aborted", item_status="rolled_back")
        journals = [stored]
        runner = RecoveryRunner(
            kodi, coordinator,
            lambda _sid: deepcopy(journals[-1]),
            lambda val: journals.append(deepcopy(val)),
            clock=lambda: "2026-12-03T10:00:00Z",
        )
        res = runner.recover_on_start(CLIENT_A)
        self.assertEqual(res["status"], "recovered")
        self.assertTrue(res["aborted"])
        self.assertEqual(coordinator.released, [SESSION_ID])
        self.assertEqual(kodi.writes, 0)

    def test_needs_recovery_journal_with_mixed_rolled_back_verified_pending_completes(self):
        coordinator = RecoveryCoordinator()
        state_zero = {"playcount": 0, "lastplayed": "", "resume": {"position": 0.0, "total": 0.0}, "userrating": None}
        items = [
            {
                "type": "movie", "kodi_id": 5, "identity": ["imdb:tt1111111"],
                "before": deepcopy(state_zero), "after": dict(state_zero, playcount=2),
                "changes": {"playcount": 2}, "status": "verified",
            },
            {
                "type": "movie", "kodi_id": 6, "identity": ["imdb:tt2222222"],
                "before": deepcopy(state_zero), "after": dict(state_zero, playcount=3),
                "changes": {"playcount": 3}, "status": "rolled_back",
            },
            {
                "type": "movie", "kodi_id": 7, "identity": ["imdb:tt3333333"],
                "before": deepcopy(state_zero), "after": dict(state_zero, playcount=4),
                "changes": {"playcount": 4}, "status": "pending",
            },
        ]
        stored = make_journal(status="needs_recovery", item_status="pending")
        stored["items"] = items
        journals = [stored]
        imdb_map = {5: "tt1111111", 6: "tt2222222", 7: "tt3333333"}
        values = {5: 2, 6: 0, 7: 0}
        writes = []

        class MultiKodi(object):
            def is_video_playing(self):
                return False

            def get_movie_details(self, kodi_id):
                return dict(state_zero, playcount=values[kodi_id], movieid=kodi_id, imdbnumber=imdb_map[kodi_id])

            def set_movie_details(self, kodi_id, changes):
                writes.append((kodi_id, dict(changes)))
                values[kodi_id] = changes["playcount"]
                return "OK"

        runner = RecoveryRunner(
            MultiKodi(), coordinator,
            lambda _sid: deepcopy(journals[-1]),
            lambda val: journals.append(deepcopy(val)),
            clock=lambda: "2026-12-03T10:00:00Z",
        )
        res = runner.recover_on_start(CLIENT_A)
        self.assertEqual(res["status"], "recovered")
        self.assertEqual(values, {5: 2, 6: 3, 7: 4})
        self.assertEqual(coordinator.released, [SESSION_ID])
        self.assertEqual(journals[-1]["status"], "committed")
        self.assertEqual([i["status"] for i in journals[-1]["items"]], ["verified", "verified", "verified"])

    def test_transaction_abort_rollback_writes_only_changed_fields(self):
        before = {"playcount": 1, "lastplayed": "2026-01-01 00:00:00", "resume": {"position": 0.0, "total": 0.0}, "userrating": None}
        plan = {
            "local_client_id": CLIENT_A,
            "changes": [
                {"type": "movie", "kodi_id": 5, "identity": ["imdb:tt1"], "before": dict(before), "changes": {"playcount": 2}},
                {"type": "movie", "kodi_id": 6, "identity": ["imdb:tt2"], "before": dict(before), "changes": {"playcount": 3}},
            ],
        }
        items = {("movie", 5): dict(before), ("movie", 6): dict(before)}
        calls = []

        class FakeKodi(object):
            def is_video_playing(self):
                return False

            def get_movie_details(self, kodi_id):
                return {"movieid": kodi_id, "imdbnumber": "tt1" if kodi_id == 5 else "tt2", **deepcopy(items[("movie", kodi_id)])}

            def set_movie_details(self, kodi_id, changes):
                calls.append((kodi_id, dict(changes)))
                items[("movie", kodi_id)].update(changes)
                return "OK"

        coord = MagicMock()
        coord.acquire.side_effect = lambda _cid, prepare=None: (prepare(SESSION_ID) if prepare else None) or SESSION_ID
        runner = TransactionRunner(FakeKodi(), coord, lambda _s, _sid: "b.json", lambda _j: None)
        aborts = [0]

        def abort_check():
            aborts[0] += 1
            return aborts[0] >= 3

        with self.assertRaises(OperationAborted):
            runner.run(plan, CLIENT_A, build_snapshot([], [], CLIENT_A, "Kodi", generated_at="2026-12-03T10:00:00Z"),
                       abort_requested=abort_check)
        self.assertEqual(calls, [(5, {"playcount": 2}), (5, {"playcount": 1})])


class AssignSudosyncIdsUncAndThrottleTests(unittest.TestCase):
    def setUp(self):
        sudosync_core._NFO_ID_CACHE.clear()
        sudosync_core._ASSIGN_IDS_LOCK_HELD = False
        self.tmp = tempfile.mkdtemp(prefix="kb_2410_assign_")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_existing_nfo_via_vfs_exists_is_not_overwritten_when_raw_xbmcvfs_false(self):
        nfo_path = "smb://nas/wideo/Film.nfo"
        movie_path = "smb://nas/wideo/Film.mkv"
        files = {nfo_path: b"<movie><title>Film</title></movie>"}

        def vfs_exists(p):
            return p in files

        def vfs_rename(s, d):
            if s not in files or d in files:
                return False
            files[d] = files.pop(s)
            return True

        def vfs_delete(p):
            return files.pop(p, None) is not None

        def vfs_write(p, payload):
            files[p] = payload.encode("utf-8") if isinstance(payload, str) else bytes(payload)
            return True

        movie = {"title": "Film", "file": movie_path, "ids": {}, "local": {"movieid": 1}}
        with patch.object(sudosync_core, "addon_settings", return_value={"base_path": "", "sudosync_id_enabled": True}), \
                patch.object(sudosync_core, "_addon_profile_path", return_value=self.tmp), \
                patch.object(sudosync_core, "_acquire_assign_ids_lock", return_value=True), \
                patch.object(sudosync_core, "_release_assign_ids_lock"), \
                patch.object(sudosync_core, "collect_library", return_value=([movie], [])), \
                patch.object(sudosync_core, "rpc"), \
                patch.object(sudosync_core, "_vfs_exists", side_effect=vfs_exists), \
                patch.object(sudosync_core, "_vfs_rename", side_effect=vfs_rename), \
                patch.object(sudosync_core, "_vfs_delete", side_effect=vfs_delete), \
                patch.object(sudosync_core, "_write_vfs_bytes", side_effect=vfs_write), \
                patch.object(sudosync_core, "_read_vfs_all", side_effect=lambda p: files.get(p, b"")), \
                patch.object(sudosync_core.xbmcvfs, "exists", return_value=False):
            res = sudosync_core.assign_sudosync_ids(show_notification=False, auto_mode=True, base_path="")

        self.assertEqual(res["movies"], 1)
        self.assertEqual(res["assigned_files"], [movie_path])
        # Original <movie> XML was preserved (uniqueid injected, not replaced by skeleton)
        text = files[nfo_path].decode("utf-8")
        self.assertIn("<title>Film</title>", text)
        self.assertIn('type="kodibridge"', text)
        self.assertIn(nfo_path + ".bak", files)

    def test_failed_backup_rename_refuses_to_overwrite_existing_nfo(self):
        nfo_path = "smb://nas/wideo/Film.nfo"
        movie_path = "smb://nas/wideo/Film.mkv"
        orig = b"<movie><title>Original</title></movie>"
        files = {nfo_path: orig}
        movie = {"title": "Film", "file": movie_path, "ids": {}, "local": {"movieid": 1}}

        with patch.object(sudosync_core, "addon_settings", return_value={"base_path": "", "sudosync_id_enabled": True}), \
                patch.object(sudosync_core, "_addon_profile_path", return_value=self.tmp), \
                patch.object(sudosync_core, "_acquire_assign_ids_lock", return_value=True), \
                patch.object(sudosync_core, "_release_assign_ids_lock"), \
                patch.object(sudosync_core, "collect_library", return_value=([movie], [])), \
                patch.object(sudosync_core, "_vfs_exists", side_effect=lambda p: p in files), \
                patch.object(sudosync_core, "_vfs_rename", return_value=False), \
                patch.object(sudosync_core, "_vfs_delete", side_effect=lambda p: files.pop(p, None) is not None), \
                patch.object(sudosync_core, "_write_vfs_bytes", side_effect=lambda p, d: files.__setitem__(p, bytes(d))), \
                patch.object(sudosync_core, "_read_vfs_all", side_effect=lambda p: files.get(p, b"")):
            res = sudosync_core.assign_sudosync_ids(show_notification=False, auto_mode=True, base_path="")

        self.assertEqual(res["movies"], 0)
        self.assertEqual(res["assigned_files"], [])
        self.assertEqual(files[nfo_path], orig)
        self.assertNotIn(nfo_path + ".new", files)

    def test_touch_assign_ids_lock_is_throttled_during_large_loop(self):
        movies = [
            {"title": "M{}".format(i), "file": "smb://nas/m/{}.mkv".format(i), "ids": {}, "local": {"movieid": i}}
            for i in range(1, 6)
        ]
        clock = [100.0]

        def fake_monotonic():
            clock[0] += 5.0  # 5s per item (< 60s interval -> 0 touches inside loop)
            return clock[0]

        with patch.object(sudosync_core, "addon_settings", return_value={"base_path": "smb://nas/.KodiBridge/", "sudosync_id_enabled": True}), \
                patch.object(sudosync_core, "_addon_profile_path", return_value=self.tmp), \
                patch.object(sudosync_core, "_acquire_assign_ids_lock", return_value=True), \
                patch.object(sudosync_core, "_release_assign_ids_lock"), \
                patch.object(sudosync_core, "_touch_assign_ids_lock") as touch_mock, \
                patch.object(sudosync_core, "collect_library", return_value=(movies, [])), \
                patch.object(sudosync_core, "_vfs_exists", return_value=False), \
                patch.object(sudosync_core, "_write_vfs_bytes"), \
                patch.object(sudosync_core, "rpc"), \
                patch.object(sudosync_core.time, "monotonic", side_effect=fake_monotonic):
            sudosync_core.assign_sudosync_ids(show_notification=False, auto_mode=True, base_path="smb://nas/.KodiBridge/")

        self.assertEqual(touch_mock.call_count, 0)


class Utf8BomAndNfoCacheTests(unittest.TestCase):
    def test_vfs_reader_and_rpc_strip_bom_on_str_and_use_stripped_path(self):
        class CredAndBomVfs(object):
            def __init__(self):
                self.files = {"smb://nas/wideo/Film.nfo": "\ufeff<?xml version=\"1.0\"?><movie><uniqueid type=\"kodibridge\">11111111-1111-4111-8111-111111111111</uniqueid></movie>"}

            def exists(self, path):
                return path in self.files

            def File(self, path, mode="r"):
                if path not in self.files:
                    raise IOError("error 1219")
                h = MagicMock()
                h.read.return_value = self.files[path]
                return h

        reader = KodiVFSMetadataReader(CredAndBomVfs(), allow_win_unc=False)
        text = reader("smb://user:pass@nas/wideo/Film.nfo", 4096)
        self.assertTrue(text.startswith("<?xml"))

        # Also test KodiJsonRpcAdapter._read_single_nfo when reader directly returns str with BOM
        def transport(req):
            q = json.loads(req)
            if q["method"] == "VideoLibrary.GetMovies":
                return json.dumps({"id": q["id"], "jsonrpc": "2.0", "result": {
                    "movies": [{"movieid": 1, "file": "smb://nas/wideo/Film.mkv", "uniqueid": {}}],
                    "limits": {"start": 0, "end": 1, "total": 1},
                }})
            return json.dumps({"id": q["id"], "jsonrpc": "2.0", "result": {}})

        adapter = KodiJsonRpcAdapter(
            transport,
            nfo_reader=lambda _p, _m: "\ufeff<?xml version=\"1.0\"?><movie><uniqueid type=\"kodibridge\">11111111-1111-4111-8111-111111111111</uniqueid></movie>",
        )
        movies = adapter.get_movies()
        self.assertEqual(movies[0]["uniqueid"].get("sudosync"), "11111111-1111-4111-8111-111111111111")
        self.assertEqual(adapter.skipped_nfos, [])

    def test_vfs_backend_read_text_falls_back_to_stripped_credentials(self):
        class CredVfs(object):
            def File(self, path, mode="r"):
                if "@" in path:
                    raise IOError("1219")
                h = MagicMock()
                h.read.return_value = '{"ok": true}'
                return h

        backend = KodiVFSBackend(CredVfs(), allow_win_unc=False)
        self.assertEqual(backend.read_text("smb://user:pw@nas/share/a.json"), '{"ok": true}')

    def test_manifest_seeding_hits_episodes_and_selective_invalidation_keeps_other_entries(self):
        tmp = tempfile.mkdtemp(prefix="kb_cache_")
        self.addCleanup(shutil.rmtree, tmp, True)
        cache_file = os.path.join(tmp, "nfo_id_cache.json")
        manifest_file = os.path.join(tmp, "assign_ids_manifest.json")
        with open(manifest_file, "w", encoding="utf-8") as f:
            json.dump({
                "id_scheme": "kodibridge-uuid",
                "modified": [
                    {"file": "smb://nas/tv/Show S01E01.nfo", "type": "episode", "sudosync_id": "ep-uuid-1"},
                    {"file": "smb://nas/m/MovieA.nfo", "type": "movie", "sudosync_id": "mov-uuid-1"},
                ],
            }, f)

        calls = []

        def transport(req):
            q = json.loads(req)
            if q["method"] == "VideoLibrary.GetEpisodes":
                return json.dumps({"id": q["id"], "jsonrpc": "2.0", "result": {
                    "episodes": [{"episodeid": 10, "season": 1, "episode": 1, "file": "smb://nas/tv/Show S01E01.mkv", "uniqueid": {}}],
                    "limits": {"start": 0, "end": 1, "total": 1},
                }})
            if q["method"] == "VideoLibrary.GetMovies":
                return json.dumps({"id": q["id"], "jsonrpc": "2.0", "result": {
                    "movies": [{"movieid": 1, "file": "smb://nas/m/MovieA.mkv", "uniqueid": {}}],
                    "limits": {"start": 0, "end": 1, "total": 1},
                }})
            return json.dumps({"id": q["id"], "jsonrpc": "2.0", "result": {}})

        adapter = KodiJsonRpcAdapter(
            transport,
            nfo_reader=lambda p, _m: calls.append(p) or None,
            cache_path=cache_file,
        )
        eps = adapter.get_episodes()
        self.assertEqual(eps[0]["uniqueid"].get("sudosync"), "ep-uuid-1")
        self.assertEqual(calls, [])

        # Invalidate only the episode path; MovieA stays cached
        removed = adapter.invalidate_nfo_cache_paths(["smb://nas/tv/Show S01E01.mkv"])
        self.assertGreater(removed, 0)
        adapter.get_movies()
        self.assertEqual(calls, [])
        adapter.get_episodes()
        self.assertEqual(calls, ["smb://nas/tv/Show S01E01.nfo"])


class SharedConfigAndLeaseFailClosedTests(unittest.TestCase):
    def test_update_shared_config_fails_closed_when_existing_config_unreadable(self):
        with patch.object(sudosync_core, "addon_settings", return_value={"base_path": "smb://nas/.KodiBridge/"}), \
                patch.object(sudosync_core, "ensure_remote_layout"), \
                patch.object(sudosync_core, "get_or_create_client_id", return_value=CLIENT_A), \
                patch.object(sudosync_core, "_vfs_mkdir_atomic", return_value=(True, True)), \
                patch.object(sudosync_core, "_vfs_exists", return_value=True), \
                patch.object(sudosync_core, "_vfs_delete"), \
                patch.object(sudosync_core, "_vfs_rmdir"), \
                patch.object(sudosync_core, "_write_vfs_bytes"), \
                patch.object(sudosync_core, "_write_vfs_json") as write_mock, \
                patch.object(sudosync_core, "_read_vfs_json", side_effect=IOError("SMB timeout")):
            with self.assertRaises(IOError):
                sudosync_core.update_shared_config(lambda _cfg: True, "smb://nas/.KodiBridge/")
        write_mock.assert_not_called()

    def test_acquire_network_lease_returns_false_when_write_fails(self):
        with patch.object(bootstrap, "_local_client_identity", return_value=(CLIENT_A, "Salon")), \
                patch.object(bootstrap, "find_active_peer_kodi", return_value=None), \
                patch.object(bootstrap, "_write_json_file", return_value=False):
            self.assertFalse(bootstrap.acquire_network_active_kodi_lease("smb://nas/.KodiBridge/", now_epoch=1000.0))

    def test_bootstrap_write_json_retries_transient_rename_failure(self):
        state = {"smb://nas/SudoSync.cfg": '{"v": 1}', "renames": 0}

        def exists(p):
            return p in state

        def delete(p):
            return state.pop(p, None) is not None

        def copy(s, d):
            if s not in state:
                return False
            state[d] = state[s]
            return True

        def rename(s, d):
            state["renames"] += 1
            if state["renames"] < 3:
                return False
            state[d] = state.pop(s)
            return True

        def make_file(p, m="r"):
            h = MagicMock()
            if "w" in m:
                h.write.side_effect = lambda data: state.__setitem__(p, data) or True
            else:
                h.read.side_effect = lambda *_a: state.get(p, "")
            return h

        with patch.object(bootstrap.xbmcvfs, "exists", side_effect=exists), \
                patch.object(bootstrap.xbmcvfs, "delete", side_effect=delete), \
                patch.object(bootstrap.xbmcvfs, "copy", side_effect=copy), \
                patch.object(bootstrap.xbmcvfs, "rename", side_effect=rename), \
                patch.object(bootstrap.xbmcvfs, "File", side_effect=make_file), \
                patch.object(bootstrap.xbmc, "sleep"):
            self.assertTrue(bootstrap._write_json_file("smb://nas/SudoSync.cfg", {"v": 2}))
        self.assertEqual(state["renames"], 3)
        self.assertIn('"v": 2', state["smb://nas/SudoSync.cfg"])


class RuntimeOptimizationAndAbortTests(unittest.TestCase):
    def test_build_v2_runtime_forwards_per_cycle_abort_to_catalog_loaders(self):
        seen_aborts = []
        kodi = MagicMock()
        kodi.is_video_playing.return_value = False
        kodi.get_movies.return_value = []
        kodi.get_episodes.return_value = []
        backend = InMemorySharedBackend()
        comps = build_v2_runtime(kodi, backend, "smb://nas/.KodiBridge", lambda _p: NoopLock(), CLIENT_A, "Kodi A")

        def tracked_load(cid, abort_requested=None):
            seen_aborts.append(("load", abort_requested))
            return None

        def tracked_peers(exclude_client_id=None, abort_requested=None):
            seen_aborts.append(("peers", abort_requested))
            return []

        comps.catalog.load = tracked_load
        comps.catalog.load_peers = tracked_peers
        cycle_abort = lambda: False
        comps.sync_engine.preview(abort_requested=cycle_abort)
        self.assertEqual(seen_aborts, [("load", cycle_abort), ("peers", cycle_abort)])

    def test_sync_cycle_and_publish_reuse_previous_snapshot_without_reloading(self):
        snap = build_snapshot([], [], CLIENT_A, "Kodi A", generated_at="2026-12-03T10:00:00Z")
        catalog = MagicMock()
        catalog.load.return_value = snap
        catalog.publish.return_value = "smb://nas/clients/client-a.json"
        engine = MagicMock()
        engine.preview.return_value = {
            "active": True,
            "aborted": False,
            "snapshot": snap,
            "previous_snapshot": snap,
            "plan": {"changes": []},
        }
        engine.publish_local_snapshot.return_value = {
            "active": True,
            "aborted": False,
            "snapshot": snap,
            "previous_snapshot": snap,
        }
        recovery = MagicMock()
        recovery.recover_on_start.return_value = {"status": "clear"}
        srv = V2ServiceRuntime(CLIENT_A, recovery, engine)
        comps = V2RuntimeComponents(srv, catalog, MagicMock(), MagicMock(), MagicMock(), sync_engine=engine, client_id=CLIENT_A)

        comps.sync_cycle()
        comps.publish_local_snapshot()
        catalog.load.assert_not_called()


class ServiceAndDefaultIntegrationTests(unittest.TestCase):
    def test_service_stops_when_post_scan_assign_loses_lease(self):
        monitor = sudosync_service.SudoSyncMonitor()
        monitor.scan_assign_pending = True
        monitor.scan_finished_at = 1000.0
        monitor.scanning = False
        iters = [0]
        monitor.abortRequested = lambda: iters[0] >= 2
        monitor.waitForAbort = lambda _t=0: (iters.__setitem__(0, iters[0] + 1) or False)

        settings = {
            "base_path": "smb://nas/.KodiBridge/",
            "client_name": "Kodi",
            "interval_seconds": 300,
            "live_poll_seconds": 60,
            "live_sync_enabled": True,
            "sudosync_id_enabled": True,
            "check_updates": False,
        }
        runtime = MagicMock()
        runtime.recover.return_value = {"status": "ready", "recovery": {"status": "clear"}}

        def fake_assign(_base, _abort, keep_alive=None, **_kw):
            keep_alive()  # returns False -> lease lost
            return {"movies": 0, "episodes": 0}

        live_cycle = MagicMock(return_value={"busy": False, "v2": {"status": "no_changes"}})
        refresh_results = iter([True, False, False])
        dialog = MagicMock()
        with patch("resources.lib.sudosync_bootstrap.run_bootstrap", return_value=True), \
                patch("resources.lib.sudosync_bootstrap.refresh_network_active_kodi_lease",
                      side_effect=lambda *_a, **_k: next(refresh_results, False)), \
                patch("resources.lib.sudosync_bootstrap.release_network_active_kodi_lease"), \
                patch("resources.lib.sudosync_bootstrap.is_network_addon_version_newer", return_value=(False, "", "2.4.10", {})), \
                patch("resources.lib.sudosync_v2.runtime.build_kodi_v2_runtime", return_value=runtime), \
                patch.object(sudosync_service, "SudoSyncMonitor", return_value=monitor), \
                patch.object(sudosync_service, "addon_settings", return_value=settings), \
                patch.object(sudosync_service, "get_or_create_client_id", return_value=CLIENT_A), \
                patch.object(sudosync_service, "read_shared_config", return_value={"initialization": {"completed": True}}), \
                patch.object(sudosync_service, "_initial_snapshot_and_analyse"), \
                patch.object(sudosync_service, "_is_playing_video", return_value=False), \
                patch.object(sudosync_service, "_assign_ids_after_scan", side_effect=fake_assign), \
                patch.object(sudosync_service, "_execute_integrated_live_cycle", live_cycle), \
                patch.object(sudosync_service.xbmcgui, "Dialog", return_value=dialog), \
                patch.object(sudosync_service.time, "time", return_value=1005.0):
            sudosync_service._run_service()

        # Startup sync waits for pending scan_assign_pending, and the loop iteration
        # where assign loses lease skips live_cycle and exits on lease refresh.
        self.assertEqual(live_cycle.call_count, 0)
        self.assertFalse(sudosync_service._HAS_ACTIVE_LEASE["held"])
        dialog.notification.assert_called()

    def test_on_settings_changed_skips_write_without_active_lease(self):
        sudosync_service._HAS_ACTIVE_LEASE["held"] = False
        monitor = sudosync_service.SudoSyncMonitor()
        with patch("resources.lib.sudosync_bootstrap.write_sudosync_cfg") as write_cfg, \
                patch.object(sudosync_service, "addon_settings", return_value={"base_path": "smb://nas/", "sudosync_id_enabled": True, "sudosync_id_prefix": ""}):
            monitor.onSettingsChanged()
        write_cfg.assert_not_called()

    def test_default_assignids_reuses_collected_items_when_preview_empty_and_publishes_changes(self):
        default_module._NFO_CHANGES["count"] = 0
        preview = sudosync_core._PreviewResult([])
        preview.collected_items = ([{"movieid": 1}], [])
        dialog = MagicMock()
        progress = MagicMock()
        progress.iscanceled.return_value = False
        with patch.object(sys, "argv", ["default.py", "assignids"]), \
                patch.object(default_module, "addon_settings", return_value={"sudosync_id_enabled": True}), \
                patch.object(default_module.xbmcgui, "Dialog", return_value=dialog), \
                patch.object(default_module.xbmcgui, "DialogProgress", return_value=progress), \
                patch.object(default_module, "preview_sudosync_ids", return_value=preview), \
                patch.object(default_module, "assign_sudosync_ids", return_value={"movies": 1, "episodes": 0}) as assign_mock, \
                patch.object(sudosync_core, "publish_kodibridge_id_change") as pub_mock, \
                patch.object(sudosync_core, "request_nfo_cache_refresh") as ref_mock:
            default_module.main()
        self.assertEqual(assign_mock.call_args.kwargs["collected_items"], preview.collected_items)
        pub_mock.assert_called_once()
        ref_mock.assert_called_once()

    def test_snapshot_item_place_uses_localized_season_word(self):
        with patch.object(sudosync_i18n, "_from_kodi", return_value=None):
            self.assertEqual(item_place({"showtitle": "Dark", "season": 2}), "Dark, sezon 2")
        with patch.object(sudosync_i18n, "_from_kodi", return_value="{0}, season {1}"):
            self.assertEqual(item_place({"showtitle": "Dark", "season": 2}), "Dark, season 2")


if __name__ == "__main__":
    unittest.main()
