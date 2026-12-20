#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# -------------------------------------------------------------------------
# KodiBridge by Sudoizm
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
# -------------------------------------------------------------------------
"""Build the release package of KodiBridge by Sudoizm from a git commit.

usage: python -I tools/build_release_zip.py [--repo DIR] [--commit HEAD] [--output DIR] [--version X.Y.Z]

The package holds exactly the files that git tracks under service.sudosync/,
so nothing from the working tree (caches, backups, unfinished edits) gets in.
One commit gives the same ZIP on the same Python and zlib: sorted names, the
commit time as the file time, no data of the building machine. The result is
checked against docs/RELEASE_PACKAGING.md and the SHA-256 is written next to
it as <name>.zip.sha256.
"""
import argparse
import hashlib
import io
import os
import posixpath
import re
import subprocess
import sys
import tarfile
import time
import zipfile
from xml.etree import ElementTree

ADDON_ID = "service.sudosync"
PACKAGE_PREFIX = "kodibridge-by-sudoizm-"
REQUIRED_FILES = ("addon.xml", "service.py", "default.py", "resources/settings.xml")
TEXT_SUFFIXES = (".py", ".xml", ".md", ".po", ".json", ".txt", ".cfg")
FORBIDDEN_PARTS = ("__pycache__",)
FORBIDDEN_SUFFIXES = (".pyc", ".pyo", ".bak", ".tmp", ".part", ".orig", ".rej")


class PackageError(ValueError):
    """The package does not follow the release rules."""


def _git(repo, *args):
    result = subprocess.run(
        ["git", "-C", repo] + list(args),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if result.returncode != 0:
        raise PackageError("git {} failed: {}".format(
            args[0], result.stderr.decode("utf-8", "replace").strip()))
    return result.stdout


def package_name(version):
    return "{}{}.zip".format(PACKAGE_PREFIX, version)


def addon_version(addon_xml):
    """Version X.Y.Z declared by addon.xml of the add-on."""
    root = ElementTree.fromstring(addon_xml)
    if root.tag != "addon" or root.attrib.get("id") != ADDON_ID:
        raise PackageError("addon.xml does not declare the add-on {}".format(ADDON_ID))
    version = str(root.attrib.get("version") or "").strip()
    if not re.match(r"^\d+\.\d+\.\d+$", version):
        raise PackageError("addon.xml declares no version X.Y.Z: {!r}".format(version))
    return version


def verify_package(zip_path, expected_version=None):
    """Check a package against the release rules. Returns the member names."""
    if not os.path.isfile(zip_path):
        raise PackageError("Package not found: {}".format(zip_path))
    with zipfile.ZipFile(zip_path, "r") as archive:
        damaged = archive.testzip()
        if damaged is not None:
            raise PackageError("Damaged member: {}".format(damaged))
        infos = archive.infolist()
        names = [info.filename for info in infos]
        if not names:
            raise PackageError("The package is empty")
        if len(set(names)) != len(names):
            raise PackageError("A file is listed twice")
        contents = {}
        for info in infos:
            name = info.filename
            parts = name.split("/")
            if len(parts) < 2 or parts[0] != ADDON_ID:
                raise PackageError("Outside {}/: {}".format(ADDON_ID, name))
            if info.is_dir() or name.endswith("/"):
                raise PackageError("Folder entries are not published: {}".format(name))
            if "\\" in name or posixpath.normpath(name) != name or any(p in ("", ".", "..") for p in parts):
                raise PackageError("Not a plain file path: {}".format(name))
            if any(part in FORBIDDEN_PARTS for part in parts) or name.lower().endswith(FORBIDDEN_SUFFIXES):
                raise PackageError("A file that does not belong to the package: {}".format(name))
            data = archive.read(info)
            if name.lower().endswith(TEXT_SUFFIXES) and b"\r\n" in data:
                raise PackageError("Windows line endings in {}".format(name))
            if name.lower().endswith(".py"):
                try:
                    compile(data, name, "exec", dont_inherit=True)
                except (SyntaxError, ValueError) as exc:
                    raise PackageError("{} does not compile: {}".format(name, exc))
            contents[name[len(ADDON_ID) + 1:]] = data

    for required in REQUIRED_FILES:
        if required not in contents:
            raise PackageError("Missing: {}/{}".format(ADDON_ID, required))
    version = addon_version(contents["addon.xml"])
    if expected_version and expected_version != version:
        raise PackageError("addon.xml declares {} and not {}".format(version, expected_version))
    if os.path.basename(zip_path) != package_name(version):
        raise PackageError("The package must be named {}".format(package_name(version)))
    return sorted(names)


def build(repo, output_dir, commit="HEAD", expected_version=None):
    """Write <output>/kodibridge-by-sudoizm-X.Y.Z.zip and its .sha256. Returns what was built."""
    repo = os.path.abspath(repo)
    commit_id = _git(repo, "rev-parse", "--verify", commit + "^{commit}").decode("ascii").strip()
    commit_time = int(_git(repo, "show", "-s", "--format=%ct", commit_id).strip())
    tree = _git(repo, "archive", "--format=tar", commit_id, ADDON_ID)
    members = []
    with tarfile.open(fileobj=io.BytesIO(tree)) as tar:
        for member in tar.getmembers():
            if member.isdir():
                continue
            if not member.isfile():
                raise PackageError("Not a regular file in git: {}".format(member.name))
            data = tar.extractfile(member).read()
            if member.name.lower().endswith(TEXT_SUFFIXES):
                if data.startswith(b"\xef\xbb\xbf"):
                    data = data[3:]
                data = data.replace(b"\r\n", b"\n")
            members.append((member.name, data))
    if not members:
        raise PackageError("git tracks no files under {}/ at {}".format(ADDON_ID, commit_id))
    members.sort(key=lambda item: item[0])
    files = dict(members)
    version = addon_version(files[ADDON_ID + "/addon.xml"])
    if expected_version and expected_version != version:
        raise PackageError("addon.xml declares {} and not {}".format(version, expected_version))

    if not os.path.isdir(output_dir):
        os.makedirs(output_dir)
    name = package_name(version)
    zip_path = os.path.join(output_dir, name)
    stamp = time.gmtime(commit_time)[:6]
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for member_name, data in members:
            info = zipfile.ZipInfo(member_name, date_time=stamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            # The same bytes on Windows and on Linux: a plain file of the add-on.
            info.create_system = 3
            info.external_attr = (0o100644 & 0xFFFF) << 16
            archive.writestr(info, data)
    names = verify_package(zip_path, expected_version=version)

    digest = hashlib.sha256()
    with open(zip_path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    with open(zip_path + ".sha256", "wb") as handle:
        handle.write("{}  {}\n".format(digest.hexdigest(), name).encode("ascii"))
    return {"path": zip_path, "sha256": digest.hexdigest(), "version": version,
            "commit": commit_id, "files": names}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build the release ZIP from a git commit.")
    default_repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    parser.add_argument("--repo", default=default_repo, help="repository to build from")
    parser.add_argument("--commit", default="HEAD", help="commit or tag (default: HEAD)")
    parser.add_argument("--output", default="", help="output folder (default: dist/ in the repository)")
    parser.add_argument("--version", default="", help="refuse a package of another version")
    args = parser.parse_args(argv)
    try:
        built = build(args.repo, args.output or os.path.join(args.repo, "dist"),
                      commit=args.commit, expected_version=args.version or None)
    except (PackageError, OSError) as exc:
        print("Not built: {}".format(exc), file=sys.stderr)
        return 1
    print(os.path.basename(built["path"]))
    print("SHA-256  {}".format(built["sha256"]))
    print("{} files from commit {}".format(len(built["files"]), built["commit"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
