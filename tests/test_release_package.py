# -*- coding: utf-8 -*-
# -------------------------------------------------------------------------
# KodiBridge by Sudoizm
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
# -------------------------------------------------------------------------
"""The release package: built from a git commit and checked against docs/RELEASE_PACKAGING.md."""
import hashlib
import importlib.util
import io
import os
import shutil
import subprocess
import tempfile
import time
import unittest
import unittest.mock
import zipfile

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _load_tool():
    spec = importlib.util.spec_from_file_location(
        "build_release_zip", os.path.join(REPO_ROOT, "tools", "build_release_zip.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _has_git_repo():
    try:
        out = subprocess.run(["git", "-C", REPO_ROOT, "rev-parse", "--verify", "HEAD"],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return out.returncode == 0
    except OSError:
        return False


@unittest.skipUnless(_has_git_repo(), "needs the git repository")
class PackageFromCommitTests(unittest.TestCase):
    """Builds the real package from HEAD: what a release would contain."""

    @classmethod
    def setUpClass(cls):
        cls.tool = _load_tool()
        cls.workdir = tempfile.mkdtemp()
        cls.built = cls.tool.build(REPO_ROOT, cls.workdir)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.workdir, True)

    def test_layout_follows_the_packaging_rules(self):
        names = self.built["files"]
        self.assertIn("service.sudosync/addon.xml", names)
        self.assertIn("service.sudosync/service.py", names)
        self.assertIn("service.sudosync/resources/settings.xml", names)
        self.assertEqual(names, sorted(names))
        # No folder entries, nothing outside the add-on, no caches or backups.
        self.assertTrue(all(name.startswith("service.sudosync/") and not name.endswith("/") for name in names))
        self.assertFalse([name for name in names if "__pycache__" in name or name.endswith((".pyc", ".bak"))])
        self.assertEqual(names, self.tool.verify_package(self.built["path"]))
        self.assertEqual(os.path.basename(self.built["path"]),
                         "kodibridge-by-sudoizm-" + self.built["version"] + ".zip")

    def test_every_file_is_text_in_utf8_or_an_image_and_compiles(self):
        with zipfile.ZipFile(self.built["path"]) as archive:
            for name in self.built["files"]:
                data = archive.read(name)
                if name.endswith(".png"):
                    self.assertTrue(data.startswith(b"\x89PNG"), name)
                    continue
                text = data.decode("utf-8", errors="strict")
                self.assertNotIn("\r", text, name)
                if name.endswith(".py"):
                    compile(text, name, "exec", dont_inherit=True)

    def test_one_commit_gives_the_same_package_twice(self):
        again = tempfile.mkdtemp()
        try:
            second = self.tool.build(REPO_ROOT, again)
            self.assertEqual(second["sha256"], self.built["sha256"])
            self.assertEqual(second["commit"], self.built["commit"])
        finally:
            shutil.rmtree(again, True)

    def test_sidecar_names_the_package_and_its_digest(self):
        with open(self.built["path"] + ".sha256", "rb") as handle:
            sidecar = handle.read().decode("ascii")
        with open(self.built["path"], "rb") as handle:
            digest = hashlib.sha256(handle.read()).hexdigest()
        self.assertEqual(sidecar, "{}  {}\n".format(digest, os.path.basename(self.built["path"])))

    def test_file_time_is_the_commit_time(self):
        stamp = subprocess.run(["git", "-C", REPO_ROOT, "show", "-s", "--format=%ct", self.built["commit"]],
                               stdout=subprocess.PIPE, check=True).stdout.decode().strip()
        expected = time.gmtime(int(stamp))[:5]
        with zipfile.ZipFile(self.built["path"]) as archive:
            for info in archive.infolist():
                self.assertEqual(info.date_time[:5], expected, info.filename)

    def test_the_addon_updater_accepts_the_package(self):
        # What the updater of an installed KodiBridge does with the file it downloads.
        import sys
        for name in ("xbmc", "xbmcaddon", "xbmcgui", "xbmcvfs"):
            sys.modules.setdefault(name, unittest.mock.MagicMock())
        sys.path.insert(0, os.path.join(REPO_ROOT, "service.sudosync"))
        try:
            from resources.lib import sudosync_core
            version = sudosync_core._validate_addon_zip_package(
                self.built["path"], self.built["version"], expected_sha256=self.built["sha256"])
            self.assertEqual(version, self.built["version"])
        finally:
            sys.path.remove(os.path.join(REPO_ROOT, "service.sudosync"))

    def test_declared_version_is_the_same_everywhere(self):
        # Working-tree files must agree with each other before committing/tagging.
        with open(os.path.join(REPO_ROOT, "service.sudosync", "addon.xml"), "rb") as handle:
            tree_version = self.tool.addon_version(handle.read())
        for name in ("README.md", "README.pl.md"):
            with io.open(os.path.join(REPO_ROOT, name), encoding="utf-8") as handle:
                self.assertIn("KodiBridge by Sudoizm " + tree_version, handle.read(2000), name)
        with io.open(os.path.join(REPO_ROOT, "service.sudosync", "CHANGELOG.md"), encoding="utf-8") as handle:
            tree_changelog = handle.read(256)
        self.assertEqual(tree_changelog.splitlines()[0], "KodiBridge by Sudoizm " + tree_version)

        # The archive built from HEAD must also have matching addon.xml and CHANGELOG.md.
        version = self.built["version"]
        with zipfile.ZipFile(self.built["path"]) as archive:
            changelog = archive.read("service.sudosync/CHANGELOG.md").decode("utf-8")
        self.assertEqual(changelog.splitlines()[0], "KodiBridge by Sudoizm " + version)


class PackageRulesTests(unittest.TestCase):
    """The checks of the packaging tool on packages made to break one rule each."""

    def setUp(self):
        self.tool = _load_tool()
        self.workdir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.workdir, True)

    def _package(self, entries, name=None, version="9.9.9"):
        addon_xml = ('<addon id="service.sudosync" version="%s"></addon>' % version).encode("utf-8")
        files = {"service.sudosync/addon.xml": addon_xml, "service.sudosync/service.py": b"x = 1\n",
                 "service.sudosync/default.py": b"y = 2\n", "service.sudosync/resources/settings.xml": b"<a/>"}
        files.update(entries)
        path = os.path.join(self.workdir, name or self.tool.package_name(version))
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for member, data in files.items():
                archive.writestr(member, data)
        return path

    def test_correct_package_passes(self):
        names = self.tool.verify_package(self._package({}))
        self.assertEqual(len(names), 4)

    def test_rejected_packages(self):
        # A file outside the add-on folder.
        path = self._package({})
        with zipfile.ZipFile(path, "a") as archive:
            archive.writestr("README.md", b"x")
        with self.assertRaisesRegex(self.tool.PackageError, "Outside"):
            self.tool.verify_package(path)

        # CRLF line endings.
        path = self._package({"service.sudosync/resources/lib/a.py": b"x = 1\r\n"})
        with self.assertRaisesRegex(self.tool.PackageError, "line endings"):
            self.tool.verify_package(path)

        # A file that does not compile.
        path = self._package({"service.sudosync/service.py": b"def broken(:\n"})
        with self.assertRaisesRegex(self.tool.PackageError, "compile"):
            self.tool.verify_package(path)

        # A cache folder from the working tree.
        path = self._package({"service.sudosync/resources/lib/__pycache__/a.cpython-311.pyc": b"\x00"})
        with self.assertRaisesRegex(self.tool.PackageError, "does not belong"):
            self.tool.verify_package(path)

        # The name does not follow the pattern.
        with self.assertRaisesRegex(self.tool.PackageError, "must be named"):
            self.tool.verify_package(self._package({}, name="service.sudosync-9.9.9.zip"))

        # Another version than the one asked for.
        with self.assertRaisesRegex(self.tool.PackageError, "not 1.0.0"):
            self.tool.verify_package(self._package({}), expected_version="1.0.0")

        # A folder entry.
        path = self._package({})
        with zipfile.ZipFile(path, "a") as archive:
            archive.writestr("service.sudosync/resources/", b"")
        with self.assertRaisesRegex(self.tool.PackageError, "Folder entries"):
            self.tool.verify_package(path)


if __name__ == "__main__":
    unittest.main()
