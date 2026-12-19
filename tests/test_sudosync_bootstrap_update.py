# -------------------------------------------------------------------------
# SudoSync for Kodi
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
# -------------------------------------------------------------------------
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.modules.setdefault("xbmc", MagicMock())
sys.modules.setdefault("xbmcaddon", MagicMock())
sys.modules.setdefault("xbmcgui", MagicMock())
sys.modules.setdefault("xbmcvfs", MagicMock())
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "service.sudosync")))

import resources.lib.sudosync_bootstrap as bootstrap
import resources.lib.sudosync_core as core
from resources.lib.sudosync_i18n import tr


class TestSentinelPathRemoval(unittest.TestCase):
    def test_empty_base_path_runs_folder_wizard(self):
        dialog = MagicMock()
        dialog.browse.return_value = ""  # Użytkownik anulował
        with patch.object(bootstrap, "get_base_path", return_value=""), \
                patch.object(bootstrap.xbmcgui, "Dialog", return_value=dialog):
            result = bootstrap.run_bootstrap()
            self.assertFalse(result)
            dialog.browse.assert_called_once_with(3, "Wybierz katalog współdzielony (np. Wideo)", "network")

    def test_custom_sentinel_path_treated_normally_and_does_not_run_folder_wizard(self):
        dialog = MagicMock()
        sentinel_path = "smb://192.168.69.100/Wideo/.SudoSync/"
        with patch.object(bootstrap, "get_base_path", return_value=sentinel_path), \
                patch.object(bootstrap, "test_vfs_rw", return_value=(True, "OK")), \
                patch.object(bootstrap, "read_sudosync_cfg", return_value=("VALID", {
                    "schema_version": 1,
                    "configuration": {"completed": True},
                    "network_settings": {"sudosync_id_enabled": False, "sudosync_id_prefix": ""},
                })), \
                patch.object(bootstrap, "apply_network_settings"), \
                patch.object(bootstrap, "ensure_no_active_peer_kodi", return_value=True), \
                patch.object(bootstrap, "acquire_network_active_kodi_lease", return_value=True), \
                patch.object(bootstrap.xbmcgui, "Dialog", return_value=dialog):
            result = bootstrap.run_bootstrap()
            self.assertTrue(result)
            dialog.browse.assert_not_called()

    def test_core_addon_settings_empty_by_default_without_sentinel(self):
        addon_mock = MagicMock()
        addon_mock.getSetting.side_effect = lambda key: "" if key == "base_path" else ""
        with patch.object(core.xbmcaddon, "Addon", return_value=addon_mock):
            settings = core.addon_settings()
            self.assertEqual(settings["base_path"], "")

    def test_core_addon_settings_accepts_sentinel_path(self):
        sentinel_path = "smb://192.168.69.100/Wideo/.SudoSync/"
        addon_mock = MagicMock()
        addon_mock.getSetting.side_effect = lambda key: sentinel_path if key == "base_path" else ""
        with patch.object(core.xbmcaddon, "Addon", return_value=addon_mock):
            settings = core.addon_settings()
            self.assertEqual(settings["base_path"], sentinel_path)


class TestSettingsAndIconIntegrity(unittest.TestCase):
    @staticmethod
    def _parse_po(path):
        entries = {}
        current_ctx = None
        current_id = None
        current_str = None
        with open(path, "r", encoding="utf-8") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if line.startswith('msgctxt "#') and line.endswith('"'):
                    current_ctx = line[len('msgctxt "#'):-1]
                elif line.startswith('msgid "') and line.endswith('"'):
                    current_id = line[len('msgid "'):-1]
                elif line.startswith('msgstr "') and line.endswith('"'):
                    current_str = line[len('msgstr "'):-1]
                    if current_ctx is not None:
                        entries[current_ctx] = (current_id, current_str)
                        current_ctx = None
        return entries

    def test_settings_xml_uses_valid_numeric_string_ids_in_both_languages(self):
        import xml.etree.ElementTree as ET
        addon_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "service.sudosync"))
        settings_path = os.path.join(addon_dir, "resources", "settings.xml")
        en_po = self._parse_po(os.path.join(addon_dir, "resources", "language", "resource.language.en_gb", "strings.po"))
        pl_po = self._parse_po(os.path.join(addon_dir, "resources", "language", "resource.language.pl_pl", "strings.po"))

        # Every string ID in en_gb must exist in pl_pl with the exact same msgid
        for ctx, (en_msgid, en_msgstr) in en_po.items():
            self.assertIn(ctx, pl_po, "Missing msgctxt #{} in pl_pl/strings.po".format(ctx))
            pl_msgid, pl_msgstr = pl_po[ctx]
            self.assertEqual(
                en_msgid,
                pl_msgid,
                "Mismatched msgid for #{}: en='{}' vs pl='{}'".format(ctx, en_msgid, pl_msgid),
            )
            self.assertTrue(en_msgstr.strip(), "Empty msgstr for #{} in en_gb".format(ctx))
            self.assertTrue(pl_msgstr.strip(), "Empty msgstr for #{} in pl_pl".format(ctx))

        root = ET.parse(settings_path).getroot()
        for elem in root.iter():
            if elem.tag not in ("category", "group", "setting"):
                continue
            if elem.attrib.get("visible", "").lower() == "false":
                continue
            label = elem.attrib.get("label", "")
            self.assertTrue(
                label.isdigit(),
                "Non-numeric label '{}' on <{} id='{}'>".format(label, elem.tag, elem.attrib.get("id")),
            )
            self.assertIn(label, pl_po, "Label ID #{} not found in pl_pl/strings.po".format(label))
            help_id = elem.attrib.get("help", "")
            if help_id:
                self.assertTrue(
                    help_id.isdigit(),
                    "Non-numeric help '{}' on <{} id='{}'>".format(help_id, elem.tag, elem.attrib.get("id")),
                )
                self.assertIn(help_id, pl_po, "Help ID #{} not found in pl_pl/strings.po".format(help_id))

    def test_addon_xml_declares_existing_icon(self):
        import xml.etree.ElementTree as ET
        addon_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "service.sudosync"))
        root = ET.parse(os.path.join(addon_dir, "addon.xml")).getroot()
        icon_el = root.find("./extension[@point='xbmc.addon.metadata']/assets/icon")
        self.assertIsNotNone(icon_el)
        self.assertEqual(icon_el.text, "resources/icon.png")
        icon_path = os.path.join(addon_dir, "resources", "icon.png")
        self.assertTrue(os.path.isfile(icon_path))
        self.assertGreater(os.path.getsize(icon_path), 1024)


class TestGitHubUpdateAndNetworkVersionGuard(unittest.TestCase):
    def test_network_version_guard_promotes_newer_local_version(self):
        cfg = {
            "schema_version": 1,
            "configuration": {"completed": True},
            "network_settings": {
                "sudosync_id_enabled": False,
                "sudosync_id_prefix": "",
                "min_addon_version": "2.0.0",
            },
        }
        with patch.object(bootstrap, "_get_local_addon_version", return_value="2.1.0"), \
                patch.object(bootstrap, "write_sudosync_cfg", return_value=True) as mock_write:
            allowed = bootstrap.enforce_network_version_guard("smb://nas/video/.SudoSync/", cfg)
            self.assertTrue(allowed)
            self.assertEqual(cfg["network_settings"]["min_addon_version"], "2.1.0")
            mock_write.assert_called_once()

    def test_network_version_guard_blocks_older_local_version_and_offers_update(self):
        cfg = {
            "schema_version": 1,
            "configuration": {"completed": True},
            "network_settings": {
                "sudosync_id_enabled": False,
                "sudosync_id_prefix": "",
                "min_addon_version": "2.1.0",
            },
        }
        dialog = MagicMock()
        dialog.yesno.side_effect = [False, False]  # Użytkownik wybiera wyłączenie do czasu aktualizacji
        with patch.object(bootstrap, "_get_local_addon_version", return_value="2.0.0"), \
                patch.object(bootstrap.xbmcgui, "Dialog", return_value=dialog):
            allowed = bootstrap.enforce_network_version_guard("smb://nas/video/.SudoSync/", cfg)
            self.assertFalse(allowed)
            dialog.ok.assert_called_once()
            self.assertIn("2.1.0", dialog.ok.call_args[0][1])

    def _zip_guard(self, install_result=None, install_error=None):
        cfg = {
            "schema_version": 1,
            "configuration": {"completed": True},
            "network_settings": {"sudosync_id_enabled": False, "sudosync_id_prefix": "", "min_addon_version": "2.1.0"},
        }
        dialog = MagicMock()
        dialog.yesno.side_effect = [False, True]  # no GitHub, yes local ZIP
        dialog.browse.return_value = "smb://nas/update.zip"
        install = MagicMock(return_value=install_result, side_effect=install_error)
        with patch.object(bootstrap, "_get_local_addon_version", return_value="2.0.0"), \
                patch.object(bootstrap.xbmcgui, "Dialog", return_value=dialog), \
                patch.object(core, "install_update_from_zip_path", install):
            allowed = bootstrap.enforce_network_version_guard("smb://nas/video/.SudoSync/", cfg)
        return allowed, dialog, install

    def test_network_version_guard_zip_installed_stops_without_paused_message(self):
        allowed, dialog, install = self._zip_guard(install_result={"installed": True})
        self.assertFalse(allowed)
        install.assert_called_once()
        dialog.ok.assert_not_called()

    def test_network_version_guard_zip_cancelled_shows_paused_message(self):
        allowed, dialog, _ = self._zip_guard(install_result={"installed": False, "cancelled": True})
        self.assertFalse(allowed)
        dialog.ok.assert_called_once()
        self.assertIn("2.1.0", dialog.ok.call_args[0][1])

    def test_network_version_guard_zip_error_shows_error_and_paused_message(self):
        allowed, dialog, _ = self._zip_guard(install_error=ValueError("bad package"))
        self.assertFalse(allowed)
        self.assertEqual(dialog.ok.call_count, 2)
        self.assertIn("bad package", dialog.ok.call_args_list[0][0][1])

    def test_find_github_update_parses_latest_release(self):
        import json
        fake_payload = json.dumps({
            "tag_name": "v2.1.0",
            "html_url": "https://github.com/BreakTechEu/KodiBridge-by-Sudoizm/releases/tag/v2.1.0",
            "assets": [
                {
                    "name": "service.sudosync-2.1.0.zip",
                    "browser_download_url": "https://github.com/BreakTechEu/KodiBridge-by-Sudoizm/releases/download/v2.1.0/service.sudosync-2.1.0.zip",
                }
            ],
        }).encode("utf-8")

        resp_mock = MagicMock()
        resp_mock.read.return_value = fake_payload
        resp_mock.__enter__.return_value = resp_mock
        resp_mock.__exit__.return_value = False

        addon_mock = MagicMock()
        addon_mock.getAddonInfo.return_value = "2.0.0"

        with patch.object(core.xbmcaddon, "Addon", return_value=addon_mock), \
                patch("urllib.request.urlopen", return_value=resp_mock):
            res = core.find_github_update()
            self.assertTrue(res["available"])
            self.assertEqual(res["version"], "2.1.0")
            self.assertEqual(res["filename"], "service.sudosync-2.1.0.zip")

    def test_find_github_update_parses_kodibridge_release_asset(self):
        import json
        filename = "kodibridge-by-sudoizm-2.1.4.zip"
        fake_payload = json.dumps({
            "tag_name": "v2.1.4",
            "html_url": "https://github.com/BreakTechEu/KodiBridge-by-Sudoizm/releases/tag/v2.1.4",
            "assets": [{
                "name": filename,
                "browser_download_url": "https://github.com/BreakTechEu/KodiBridge-by-Sudoizm/releases/download/v2.1.4/" + filename,
            }],
        }).encode("utf-8")

        resp_mock = MagicMock()
        resp_mock.read.return_value = fake_payload
        resp_mock.__enter__.return_value = resp_mock
        resp_mock.__exit__.return_value = False
        addon_mock = MagicMock()
        addon_mock.getAddonInfo.return_value = "2.1.3"

        with patch.object(core.xbmcaddon, "Addon", return_value=addon_mock), \
                patch("urllib.request.urlopen", return_value=resp_mock):
            res = core.find_github_update()
            self.assertTrue(res["available"])
            self.assertEqual(res["version"], "2.1.4")
            self.assertEqual(res["filename"], filename)

    def test_maybe_check_github_update_daily_respects_day_and_consent(self):
        status_store = {"last_github_update_check_epoch": 1000.0}
        dialog = MagicMock()
        dialog.yesno.return_value = False  # Użytkownik klika "Później"

        with patch.object(core, "addon_settings", return_value={"check_updates": True}), \
                patch.object(core, "read_local_status", side_effect=lambda: dict(status_store)), \
                patch.object(core, "_write_local_json", side_effect=lambda _p, data: status_store.update(data)), \
                patch.object(core, "find_github_update", return_value={
                    "available": True,
                    "version": "2.1.0",
                    "current_version": "2.0.0",
                }) as mock_find, \
                patch.object(core, "install_github_update") as mock_install, \
                patch.object(core.xbmcgui, "Dialog", return_value=dialog):
            # Ten sam dzień (1h później) -> nie odpytuje GitHuba
            early = core.maybe_check_github_update_daily(now_epoch=4600.0, ask_and_install=True)
            self.assertFalse(early.get("checked", True))
            self.assertEqual(early.get("reason"), "not_due")
            mock_find.assert_not_called()

            # Następny dzień -> odpytuje GitHuba i pyta o zgodę
            due = core.maybe_check_github_update_daily(now_epoch=1000.0 + 86401.0, ask_and_install=True)
            self.assertTrue(due.get("available"))
            mock_find.assert_called_once()
            dialog.yesno.assert_called_once()
            mock_install.assert_not_called()

    def _daily_check_at(self, last_check, now):
        status_store = {"last_github_update_check_epoch": last_check}
        with patch.object(core, "addon_settings", return_value={"check_updates": True}), \
                patch.object(core, "read_local_status", side_effect=lambda: dict(status_store)), \
                patch.object(core, "_write_local_json", side_effect=lambda _p, data: status_store.update(data)), \
                patch.object(core, "find_github_update", return_value={"available": False}) as mock_find:
            result = core.maybe_check_github_update_daily(now_epoch=now, ask_and_install=False)
        return result, mock_find.call_count, status_store

    def test_daily_update_check_follows_local_calendar_day(self):
        from datetime import datetime
        late_evening = datetime(2026, 10, 28, 23, 58).timestamp()
        after_midnight = datetime(2026, 10, 29, 0, 2).timestamp()
        morning = datetime(2026, 10, 29, 7, 0).timestamp()
        next_evening = datetime(2026, 10, 29, 23, 59).timestamp()

        # A new calendar day is due even 4 minutes after the previous check.
        _, calls, store = self._daily_check_at(late_evening, after_midnight)
        self.assertEqual(calls, 1)
        self.assertEqual(store["last_github_update_check_epoch"], after_midnight)

        # Later the same day: not due, even almost 24 hours later.
        result, calls, _ = self._daily_check_at(morning - 3600, next_evening)
        self.assertEqual(calls, 0)
        self.assertEqual(result.get("reason"), "not_due")

    def test_daily_update_check_runs_after_clock_moved_back_a_day(self):
        from datetime import datetime
        last = datetime(2026, 10, 30, 9, 0).timestamp()
        now = datetime(2026, 10, 29, 9, 0).timestamp()
        _, calls, _ = self._daily_check_at(last, now)
        self.assertEqual(calls, 1)

    def test_mask_vfs_credentials_strips_login_and_password(self):
        raw_url = "smb://user:Secret%24Pass@192.168.69.100/Wideo/.SudoSync/"
        self.assertEqual(
            core.mask_vfs_credentials(raw_url),
            "smb://192.168.69.100/Wideo/.SudoSync/",
        )
        self.assertEqual(
            bootstrap.mask_vfs_credentials(raw_url),
            "smb://192.168.69.100/Wideo/.SudoSync/",
        )

    def test_addon_settings_prefix_fallback_strips_credentials(self):
        raw_url = "smb://admin:TajneHaslo@192.168.69.100/Wideo/.SudoSync/"
        addon_mock = MagicMock()
        addon_mock.getSetting.side_effect = lambda key: raw_url if key == "base_path" else ""
        with patch.object(core.xbmcaddon, "Addon", return_value=addon_mock):
            settings = core.addon_settings()
            self.assertEqual(settings["sudosync_id_prefix"], "192.168.69.100")
            self.assertNotIn("TajneHaslo", settings["sudosync_id_prefix"])

    def test_network_active_kodi_lease_blocks_second_active_client_and_allows_expired_takeover(self):
        lock_store = {
            "client_id": "client-A",
            "client_name": "Salon",
            "updated_at_epoch": 1000.0,
        }
        dialog = MagicMock()
        with patch.object(bootstrap, "_local_client_identity", return_value=("client-B", "Sypialnia")), \
                patch.object(bootstrap, "_read_json_file", return_value=("VALID", dict(lock_store))), \
                patch.object(bootstrap, "_write_json_file", return_value=True) as mock_write, \
                patch.object(bootstrap.xbmcgui, "Dialog", return_value=dialog):
            # Lease held by client-A is only 50s old (< 180s TTL) -> blocks client-B
            allowed = bootstrap.acquire_network_active_kodi_lease("smb://nas/video/.SudoSync/", now_epoch=1050.0)
            self.assertFalse(allowed)
            dialog.ok.assert_called_once()
            self.assertIn("Salon", dialog.ok.call_args[0][1])
            mock_write.assert_not_called()

        # After TTL expires (e.g. 1300.0 - 1000.0 = 300s > 180s), client-B takes over the lease
        written = {}

        def read_back(_path):
            return "VALID", dict(written or lock_store)

        with patch.object(bootstrap, "_local_client_identity", return_value=("client-B", "Sypialnia")), \
                patch.object(bootstrap, "_read_json_file", side_effect=read_back), \
                patch.object(bootstrap, "_write_json_file", side_effect=lambda _p, obj: written.update(obj) or True) as mock_write:
            allowed = bootstrap.acquire_network_active_kodi_lease("smb://nas/video/.SudoSync/", now_epoch=1300.0)
            self.assertTrue(allowed)
            self.assertEqual(written["client_id"], "client-B")
            self.assertEqual(written["client_name"], "Sypialnia")
            self.assertEqual(written["updated_at_epoch"], 1300.0)
            mock_write.assert_called_once()

    def test_refresh_and_release_network_active_kodi_lease(self):
        lock_store = {
            "client_id": "client-A",
            "client_name": "Salon",
            "updated_at_epoch": 1000.0,
        }
        written = {}
        with patch.object(bootstrap, "_read_json_file", return_value=("VALID", dict(lock_store))), \
                patch.object(bootstrap, "_local_client_identity", return_value=("client-A", "Salon")), \
                patch.object(bootstrap, "_write_json_file", side_effect=lambda _p, obj: written.update(obj) or True), \
                patch.object(bootstrap.xbmcvfs, "exists", return_value=True), \
                patch.object(bootstrap.xbmcvfs, "delete") as mock_delete:
            self.assertTrue(bootstrap.refresh_network_active_kodi_lease("smb://nas/video/.SudoSync/", now_epoch=1060.0))
            self.assertEqual(written["updated_at_epoch"], 1060.0)
            self.assertTrue(bootstrap.release_network_active_kodi_lease("smb://nas/video/.SudoSync/"))
            mock_delete.assert_called_once()

    def test_refresh_network_active_kodi_lease_returns_false_on_peer_conflict(self):
        lock_store = {
            "client_id": "client-Peer",
            "client_name": "Sypialnia",
            "updated_at_epoch": 1050.0,
        }
        with patch.object(bootstrap, "_read_json_file", return_value=("VALID", dict(lock_store))), \
                patch.object(bootstrap, "_local_client_identity", return_value=("client-Local", "Salon")):
            # Peer updated at 1050, now is 1080 (30s ago, well within 180s TTL) -> conflict
            self.assertFalse(bootstrap.refresh_network_active_kodi_lease("smb://nas/video/.SudoSync/", now_epoch=1080.0))

    def test_refresh_network_active_kodi_lease_returns_false_when_network_version_upgraded(self):
        cfg = {
            "schema_version": 1,
            "configuration": {"completed": True},
            "network_settings": {"min_addon_version": "2.1.0"},
        }
        with patch.object(bootstrap, "_get_local_addon_version", return_value="2.0.2"), \
                patch.object(bootstrap, "read_sudosync_cfg", return_value=("VALID", cfg)), \
                patch.object(bootstrap, "_local_client_identity", return_value=("client-Local", "Salon")):
            self.assertFalse(bootstrap.refresh_network_active_kodi_lease("smb://nas/video/.SudoSync/", now_epoch=1080.0))

    def test_service_loop_exits_when_lease_lost_on_refresh(self):
        import service as sudosync_service
        mock_monitor = MagicMock()
        mock_monitor.aborted = False
        mock_monitor.dirty = False
        mock_monitor.scanning = False
        mock_monitor.abortRequested.return_value = False

        dialog_mock = MagicMock()
        with patch("resources.lib.sudosync_bootstrap.run_bootstrap", return_value=True), \
                patch("resources.lib.sudosync_v2.runtime.build_kodi_v2_runtime", return_value=MagicMock()), \
                patch.object(sudosync_service, "SudoSyncMonitor", return_value=mock_monitor), \
                patch.object(sudosync_service, "addon_settings", return_value={
                    "base_path": "smb://nas/video/.SudoSync/",
                    "client_name": "Salon",
                    "interval_seconds": 300,
                    "live_poll_seconds": 60,
                    "live_sync_enabled": False,
                }), \
                patch.object(sudosync_service, "read_shared_config", return_value={"initialization": {"completed": False}}), \
                patch.object(sudosync_service, "_initial_snapshot_and_analyse"), \
                patch.object(sudosync_service.time, "time", side_effect=[1000.0, 1070.0]), \
                patch("resources.lib.sudosync_bootstrap.refresh_network_active_kodi_lease", return_value=False) as mock_refresh, \
                patch("resources.lib.sudosync_bootstrap.find_active_peer_kodi", return_value=("client-Peer", "Sypialnia")), \
                patch("resources.lib.sudosync_bootstrap.acquire_network_active_kodi_lease") as mock_acquire, \
                patch.object(sudosync_service.xbmcgui, "Dialog", return_value=dialog_mock), \
                patch("resources.lib.sudosync_bootstrap.release_network_active_kodi_lease") as mock_release:
            sudosync_service._run_service()

        mock_refresh.assert_called_once()
        # Another Kodi holds the lease: the service stops and says so; it does not take the lease.
        mock_acquire.assert_not_called()
        dialog_mock.notification.assert_called_once()
        self.assertEqual(dialog_mock.notification.call_args[0][1], tr(32216))
        mock_release.assert_called_once()

    def test_service_stops_before_any_sync_when_bootstrap_version_guard_blocks(self):
        """run_bootstrap() runs the network version guard first; a refusal stops the service before v2 starts."""
        import service as sudosync_service
        with patch("resources.lib.sudosync_bootstrap.run_bootstrap", return_value=False), \
                patch.object(sudosync_service, "SudoSyncMonitor", return_value=MagicMock()), \
                patch.object(sudosync_service, "addon_settings", return_value={"base_path": "smb://nas/video/.SudoSync/"}), \
                patch("resources.lib.sudosync_v2.runtime.build_kodi_v2_runtime") as mock_build, \
                patch.object(sudosync_service, "_execute_integrated_live_cycle") as mock_cycle, \
                patch.object(sudosync_service, "_initial_snapshot_and_analyse") as mock_init, \
                patch.object(sudosync_service, "maybe_check_github_update_daily") as mock_daily:
            sudosync_service._run_service()
        mock_build.assert_not_called()
        mock_cycle.assert_not_called()
        mock_init.assert_not_called()
        mock_daily.assert_not_called()

    def test_bootstrap_runs_version_guard_before_lease_and_settings(self):
        cfg = {
            "schema_version": 1,
            "configuration": {"completed": True},
            "network_settings": {"sudosync_id_enabled": False, "sudosync_id_prefix": "", "min_addon_version": "2.2.0"},
        }
        with patch.object(bootstrap, "get_base_path", return_value="smb://nas/video/.SudoSync/"), \
                patch.object(bootstrap, "test_vfs_rw", return_value=(True, "")), \
                patch.object(bootstrap, "ensure_no_active_peer_kodi", return_value=True), \
                patch.object(bootstrap, "read_sudosync_cfg", return_value=("VALID", cfg)), \
                patch.object(bootstrap, "enforce_network_version_guard", return_value=False) as mock_guard, \
                patch.object(bootstrap, "acquire_network_active_kodi_lease") as mock_lease, \
                patch.object(bootstrap, "apply_network_settings") as mock_apply:
            self.assertFalse(bootstrap.run_bootstrap())
        mock_guard.assert_called_once()
        mock_lease.assert_not_called()
        mock_apply.assert_not_called()

    def test_service_loop_defers_version_prompt_until_playback_stops(self):
        import service as sudosync_service
        mock_monitor = MagicMock()
        mock_monitor.dirty = False
        mock_monitor.scanning = False
        mock_monitor.abortRequested.return_value = False
        mock_monitor.waitForAbort.return_value = False

        playing = [True, True, False]

        def fake_playing():
            return playing.pop(0) if playing else False

        with patch("resources.lib.sudosync_bootstrap.run_bootstrap", return_value=True), \
                patch("resources.lib.sudosync_v2.runtime.build_kodi_v2_runtime", return_value=MagicMock()), \
                patch.object(sudosync_service, "SudoSyncMonitor", return_value=mock_monitor), \
                patch.object(sudosync_service, "addon_settings", return_value={
                    "base_path": "smb://nas/video/.SudoSync/",
                    "client_name": "Salon",
                    "interval_seconds": 300,
                    "live_poll_seconds": 60,
                    "live_sync_enabled": False,
                }), \
                patch.object(sudosync_service, "read_shared_config", return_value={"initialization": {"completed": False}}), \
                patch.object(sudosync_service, "_initial_snapshot_and_analyse"), \
                patch.object(sudosync_service, "_is_playing_video", side_effect=fake_playing), \
                patch.object(sudosync_service.time, "time", side_effect=[1000.0, 1070.0]), \
                patch("resources.lib.sudosync_bootstrap.refresh_network_active_kodi_lease", return_value=False), \
                patch("resources.lib.sudosync_bootstrap.is_network_addon_version_newer",
                      return_value=(True, "2.2.0", "2.1.4", {})), \
                patch("resources.lib.sudosync_bootstrap.enforce_network_version_guard", return_value=False) as mock_guard, \
                patch("resources.lib.sudosync_bootstrap.release_network_active_kodi_lease"):
            sudosync_service._run_service()

        # The prompt is shown once, only after playback has stopped.
        mock_guard.assert_called_once()
        self.assertEqual(playing, [])
        self.assertGreaterEqual(mock_monitor.waitForAbort.call_count, 2)


    def test_ensure_client_enrolled_and_initialized_populates_shared_cfg(self):
        shared_cfg = {}

        def fake_update_shared(mutator, _base_path):
            mutator(shared_cfg)
            return shared_cfg

        with patch.object(bootstrap, "_local_client_identity", return_value=("client-1", "Salon")), \
                patch.object(core, "read_shared_config", return_value=shared_cfg), \
                patch.object(core, "update_shared_config", side_effect=fake_update_shared):
            bootstrap._ensure_client_enrolled_and_initialized("smb://nas/video/.SudoSync/")
            init = shared_cfg["initialization"]
            self.assertEqual(init["base_client_id"], "client-1")
            self.assertEqual(init["base_client_name"], "Salon")
            self.assertTrue(init["completed"])


class TestActivePeerCheckedBeforeSharedWrites(unittest.TestCase):
    """Another active Kodi must be detected before bootstrap touches the shared folder."""

    CFG = {
        "schema_version": 2,
        "configuration": {"completed": True},
        "network_settings": {"sudosync_id_enabled": True, "sudosync_id_prefix": "", "min_addon_version": "2.2.14"},
    }

    def _lock_reader(self, locks):
        self._written = {}

        def read(path):
            if path in self._written:
                return "VALID", dict(self._written[path])
            for suffix, doc in locks.items():
                if path.endswith(suffix):
                    return "VALID", dict(doc)
            return "NOT_FOUND", None
        return read

    def _writer(self, path, obj):
        self._written[path] = dict(obj)
        return True

    def _run(self, base_path, locks, wizard_cfg_missing=False):
        dialog = MagicMock()
        mocks = {}
        with patch.object(bootstrap, "get_base_path", return_value=base_path), \
                patch.object(bootstrap, "_local_client_identity", return_value=("client-PC", "PC")), \
                patch.object(bootstrap.time, "time", return_value=1050.0), \
                patch.object(bootstrap, "_read_json_file", side_effect=self._lock_reader(locks)), \
                patch.object(bootstrap, "_write_json_file", side_effect=self._writer) as mocks["write"], \
                patch.object(bootstrap, "test_vfs_rw", return_value=(True, "OK")) as mocks["rw"], \
                patch.object(bootstrap, "migrate_legacy_shared_folder") as mocks["migrate"], \
                patch.object(bootstrap, "release_network_active_kodi_lease") as mocks["release"], \
                patch.object(bootstrap, "set_base_path") as mocks["set_base"], \
                patch.object(bootstrap, "read_sudosync_cfg",
                             return_value=("NOT_FOUND", None) if wizard_cfg_missing else ("VALID", dict(self.CFG))) as mocks["read_cfg"], \
                patch.object(bootstrap, "enforce_network_version_guard", return_value=True) as mocks["guard"], \
                patch.object(bootstrap, "run_new_config_wizard", return_value=False) as mocks["wizard"], \
                patch.object(bootstrap, "run_migration_wizard", return_value=False) as mocks["migration_wizard"], \
                patch.object(bootstrap, "apply_network_settings") as mocks["apply"], \
                patch.object(bootstrap, "_ensure_client_enrolled_and_initialized") as mocks["enroll"], \
                patch.object(bootstrap.xbmcgui, "Dialog", return_value=dialog):
            result = bootstrap.run_bootstrap()
        return result, dialog, mocks

    def _assert_nothing_touched(self, mocks):
        for name in ("write", "rw", "migrate", "release", "set_base", "read_cfg", "guard",
                     "wizard", "migration_wizard", "apply", "enroll"):
            mocks[name].assert_not_called()

    def test_fresh_peer_lease_stops_before_rw_test_cfg_and_version_guard(self):
        locks = {".KodiBridge/active_kodi_lock.json": {"client_id": "client-BOX", "client_name": "Box", "updated_at_epoch": 1000.0}}
        result, dialog, mocks = self._run("smb://nas/video/.KodiBridge/", locks)
        self.assertFalse(result)
        dialog.ok.assert_called_once()
        self.assertIn("Box", dialog.ok.call_args[0][1])
        self._assert_nothing_touched(mocks)

    def test_fresh_peer_lease_stops_before_new_config_wizard(self):
        locks = {".KodiBridge/active_kodi_lock.json": {"client_id": "client-BOX", "client_name": "Box", "updated_at_epoch": 1000.0}}
        result, dialog, mocks = self._run("smb://nas/video/.KodiBridge/", locks, wizard_cfg_missing=True)
        self.assertFalse(result)
        self._assert_nothing_touched(mocks)

    def test_peer_lease_in_legacy_folder_stops_before_migration(self):
        locks = {".SudoSync/active_kodi_lock.json": {"client_id": "client-OLD", "client_name": "Win10", "updated_at_epoch": 1000.0}}
        result, dialog, mocks = self._run("smb://nas/video/.SudoSync/", locks)
        self.assertFalse(result)
        self.assertIn("Win10", dialog.ok.call_args[0][1])
        self._assert_nothing_touched(mocks)

    def test_expired_or_own_lease_lets_bootstrap_continue(self):
        for doc in ({"client_id": "client-BOX", "client_name": "Box", "updated_at_epoch": 800.0},
                    {"client_id": "client-PC", "client_name": "PC", "updated_at_epoch": 1040.0}):
            locks = {".KodiBridge/active_kodi_lock.json": doc}
            result, dialog, mocks = self._run("smb://nas/video/.KodiBridge/", locks)
            self.assertTrue(result)
            dialog.ok.assert_not_called()
            mocks["rw"].assert_called_once()
            mocks["guard"].assert_called_once()
            mocks["write"].assert_called_once()  # own lease written after the version guard

    def test_find_active_peer_kodi_is_read_only(self):
        lock = {"client_id": "client-BOX", "client_name": "Box", "updated_at_epoch": 1000.0}
        with patch.object(bootstrap, "_local_client_identity", return_value=("client-PC", "PC")), \
                patch.object(bootstrap, "_read_json_file", return_value=("VALID", dict(lock))), \
                patch.object(bootstrap, "_write_json_file") as mock_write, \
                patch.object(bootstrap, "_b_delete") as mock_delete:
            self.assertEqual(bootstrap.find_active_peer_kodi("smb://nas/video/.KodiBridge/", now_epoch=1050.0),
                             ("client-BOX", "Box"))
            self.assertIsNone(bootstrap.find_active_peer_kodi("smb://nas/video/.KodiBridge/", now_epoch=1300.0))
        mock_write.assert_not_called()
        mock_delete.assert_not_called()

    def test_unreadable_lock_does_not_block_start(self):
        with patch.object(bootstrap, "_local_client_identity", return_value=("client-PC", "PC")), \
                patch.object(bootstrap, "_read_json_file", return_value=("IO_ERROR", None)):
            self.assertIsNone(bootstrap.find_active_peer_kodi("smb://nas/video/.KodiBridge/", now_epoch=1050.0))


class FakeVfs(object):
    """In-memory xbmcvfs stand-in with switchable failures."""

    def __init__(self, files=None, copy_ok=True, rename_ok=True):
        self.files = dict(files or {})
        self.copy_ok = copy_ok
        self.rename_ok = rename_ok
        self.deleted = []

    def exists(self, path):
        return path in self.files

    def delete(self, path):
        self.deleted.append(path)
        return self.files.pop(path, None) is not None

    def copy(self, src, dst):
        if not self.copy_ok or src not in self.files:
            return False
        self.files[dst] = self.files[src]
        return True

    def rename(self, src, dst):
        if not self.rename_ok or src not in self.files:
            return False
        self.files[dst] = self.files.pop(src)
        return True

    def File(self, path, mode="r"):
        vfs = self
        handle = MagicMock()
        if "w" in mode:
            def _write(data):
                vfs.files[path] = data
                return True
            handle.write.side_effect = _write
        else:
            handle.read.side_effect = lambda *_a: vfs.files.get(path, "")
        return handle


class TestAtomicJsonWrite(unittest.TestCase):
    PATH = "smb://nas/video/.SudoSync/SudoSync.cfg"

    def _run(self, vfs, obj=None):
        patches = [
            patch.object(bootstrap.xbmcvfs, name, side_effect=getattr(vfs, name))
            for name in ("exists", "delete", "copy", "rename", "File")
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return bootstrap._write_json_file(self.PATH, obj if obj is not None else {"v": 2})

    def test_success_replaces_original_and_keeps_backup(self):
        vfs = FakeVfs({self.PATH: '{"v": 1}'})
        self.assertTrue(self._run(vfs))
        self.assertIn('"v": 2', vfs.files[self.PATH])
        self.assertEqual(vfs.files[self.PATH + ".bak"], '{"v": 1}')
        self.assertNotIn(self.PATH + ".tmp", vfs.files)

    def test_first_write_without_original_succeeds(self):
        vfs = FakeVfs()
        self.assertTrue(self._run(vfs))
        self.assertIn('"v": 2', vfs.files[self.PATH])

    def test_failed_backup_copy_preserves_original_and_removes_tmp(self):
        vfs = FakeVfs({self.PATH: '{"v": 1}'}, copy_ok=False)
        self.assertFalse(self._run(vfs))
        self.assertEqual(vfs.files[self.PATH], '{"v": 1}')
        self.assertNotIn(self.PATH, vfs.deleted)
        self.assertNotIn(self.PATH + ".tmp", vfs.files)

    def test_failed_rename_restores_original_from_bak(self):
        vfs = FakeVfs({self.PATH: '{"v": 1}'}, rename_ok=False)
        self.assertFalse(self._run(vfs))
        self.assertEqual(vfs.files[self.PATH], '{"v": 1}')
        self.assertNotIn(self.PATH + ".tmp", vfs.files)

    def test_empty_tmp_file_is_rejected_before_touching_original(self):
        vfs = FakeVfs({self.PATH: '{"v": 1}'})
        with patch.object(bootstrap, "_read_back_size", return_value=0):
            self.assertFalse(self._run(vfs))
        self.assertEqual(vfs.files[self.PATH], '{"v": 1}')
        self.assertNotIn(self.PATH, vfs.deleted)
        self.assertNotIn(self.PATH + ".bak", vfs.files)


def _make_zip(path, entries):
    import zipfile
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, payload in entries.items():
            zf.writestr(name, payload)
    return path


ADDON_XML = b'<addon id="service.sudosync" version="2.1.0"></addon>'


class TestUpdateIntegrityAndZipLimits(unittest.TestCase):
    def setUp(self):
        import shutil
        import tempfile
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _zip(self, extra=None, name="pkg.zip"):
        entries = {"service.sudosync/addon.xml": ADDON_XML}
        entries.update(extra or {})
        return _make_zip(os.path.join(self.tmp, name), entries)

    @staticmethod
    def _sha(path):
        import hashlib
        with open(path, "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()

    def test_matching_sha256_is_accepted(self):
        path = self._zip()
        self.assertEqual(core._validate_addon_zip_package(path, "2.1.0", expected_sha256=self._sha(path)), "2.1.0")

    def test_mismatching_sha256_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            core._validate_addon_zip_package(self._zip(), "2.1.0", expected_sha256="0" * 64)

    def test_malformed_expected_sha256_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            core._validate_addon_zip_package(self._zip(), "2.1.0", expected_sha256="not-a-hash")

    def test_too_many_files_is_rejected(self):
        extra = {"service.sudosync/f{}.txt".format(i): b"x" for i in range(core.MAX_ZIP_FILES + 1)}
        with self.assertRaisesRegex(ValueError, "zbyt wiele"):
            core._validate_addon_zip_package(self._zip(extra), "2.1.0")

    def test_oversized_single_file_is_rejected(self):
        extra = {"service.sudosync/big.bin": b"\0" * (core.MAX_ZIP_FILE_BYTES + 1)}
        with self.assertRaisesRegex(ValueError, "limit"):
            core._validate_addon_zip_package(self._zip(extra), "2.1.0")

    def test_oversized_total_is_rejected(self):
        chunk = b"\0" * (core.MAX_ZIP_FILE_BYTES - 1024)
        extra = {"service.sudosync/b{}.bin".format(i): chunk for i in range(3)}
        with self.assertRaisesRegex(ValueError, "limit"):
            core._validate_addon_zip_package(self._zip(extra), "2.1.0")

    def test_streaming_extraction_enforces_limit_even_if_header_would_pass(self):
        path = self._zip({"service.sudosync/data.bin": b"A" * 5000})
        addon_dir = os.path.join(self.tmp, "service.sudosync")
        os.makedirs(addon_dir)
        addon = MagicMock()
        addon.getAddonInfo.return_value = addon_dir
        with patch.object(core, "MAX_ZIP_FILE_BYTES", 1000), \
                patch.object(core.xbmcaddon, "Addon", return_value=addon), \
                patch.object(core.xbmcvfs, "translatePath", side_effect=lambda p: p):
            with self.assertRaisesRegex(ValueError, "limit rozmiaru"):
                core._extract_and_swap_addon(path, "2.1.0", "test", show_dialogs=False)
        self.assertTrue(os.path.isdir(addon_dir))
        self.assertFalse(os.path.exists(addon_dir + ".__sudosync_update__"))

    def _install(self, info, data):
        import io
        info = dict(info, available=True, version="2.1.0", filename="service.sudosync-2.1.0.zip",
                    download_url="https://github.com/x/y/releases/download/v2.1.0/service.sudosync-2.1.0.zip")
        with patch("urllib.request.urlopen", side_effect=lambda *_a, **_k: io.BytesIO(data)), \
                patch.object(core.xbmcvfs, "translatePath", return_value=self.tmp), \
                patch.object(core, "_extract_and_swap_addon", return_value={"installed": True}) as mock_extract:
            try:
                return core.install_github_update(update_info=info, show_dialogs=False), mock_extract
            except Exception as exc:
                return exc, mock_extract

    def test_install_rejects_sha_mismatch_and_deletes_downloaded_zip(self):
        path = self._zip()
        with open(path, "rb") as handle:
            data = handle.read()
        result, mock_extract = self._install({"sha256": "f" * 64}, data)
        self.assertIsInstance(result, ValueError)
        mock_extract.assert_not_called()
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "service.sudosync-2.1.0.zip")))

    def test_install_fails_closed_when_no_checksum_available(self):
        path = self._zip()
        with open(path, "rb") as handle:
            data = handle.read()
        result, mock_extract = self._install({}, data)
        self.assertIsInstance(result, ValueError)
        self.assertIn("SHA-256", str(result))
        mock_extract.assert_not_called()

    def test_install_accepts_matching_sha_and_extracts(self):
        path = self._zip()
        with open(path, "rb") as handle:
            data = handle.read()
        result, mock_extract = self._install({"sha256": self._sha(path)}, data)
        self.assertEqual(result, {"installed": True})
        mock_extract.assert_called_once()

    def test_sha256_text_parsing_variants(self):
        digest = "ab" * 32
        self.assertEqual(core._sha256_from_text(digest + "  service.sudosync-2.1.0.zip\n", "service.sudosync-2.1.0.zip"), digest)
        self.assertEqual(core._sha256_from_text(digest + " *service.sudosync-2.1.0.zip", "service.sudosync-2.1.0.zip"), digest)
        self.assertEqual(core._sha256_from_text(digest + "\n", "anything.zip"), digest)
        self.assertIsNone(core._sha256_from_text(digest + "  other.zip\n", "service.sudosync-2.1.0.zip"))
        self.assertEqual(core._normalize_sha256("SHA256:" + digest.upper()), digest)

    def test_find_github_update_reads_digest_body_and_sidecar(self):
        import json
        digest = "cd" * 32
        name = "service.sudosync-2.1.0.zip"
        url = "https://github.com/x/y/releases/download/v2.1.0/" + name

        def run(release):
            resp = MagicMock()
            resp.read.return_value = json.dumps(release).encode("utf-8")
            resp.__enter__.return_value = resp
            resp.__exit__.return_value = False
            addon = MagicMock()
            addon.getAddonInfo.return_value = "2.0.0"
            with patch.object(core.xbmcaddon, "Addon", return_value=addon), \
                    patch("urllib.request.urlopen", return_value=resp):
                return core.find_github_update()

        asset = {"name": name, "browser_download_url": url}
        self.assertEqual(run({"tag_name": "v2.1.0", "assets": [dict(asset, digest="sha256:" + digest)]})["sha256"], digest)
        self.assertEqual(run({"tag_name": "v2.1.0", "body": "SHA-256\n{}  {}".format(digest, name), "assets": [asset]})["sha256"], digest)
        sidecar = {"name": name + ".sha256", "browser_download_url": url + ".sha256"}
        res = run({"tag_name": "v2.1.0", "assets": [asset, sidecar]})
        self.assertEqual(res["sha256"], "")
        self.assertEqual(res["sha256_url"], url + ".sha256")



if __name__ == "__main__":
    unittest.main()
