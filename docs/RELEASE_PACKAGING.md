# KodiBridge by Sudoizm — release packaging

This document defines the packaging rules for future 2.x releases. It does not
rename, replace, or otherwise modify existing GitHub Release assets.

## Release ZIP filename

For every new 2.x release, publish the add-on archive with this exact pattern:

`kodibridge-by-sudoizm-X.Y.Z.zip`

Replace `X.Y.Z` with the version declared in
`service.sudosync/addon.xml`. For example, version 2.1.4 must be published as
`kodibridge-by-sudoizm-2.1.4.zip`.

If a SHA-256 sidecar file is published, name it by appending `.sha256` to the
archive filename: `kodibridge-by-sudoizm-2.1.4.zip.sha256`. The checksum file
must contain the SHA-256 digest of that exact ZIP and identify the same filename.

## Required archive layout

The archive root must contain the add-on directory:

```text
service.sudosync/
  addon.xml
  service.py
  default.py
  resources/
  ...
```

Do not rename the internal `service.sudosync/` directory or the Kodi add-on ID
`service.sudosync`. The product's display name is KodiBridge by Sudoizm, but
the technical add-on ID remains unchanged to preserve installed configurations
and update-in-place behavior.

## Compatibility and historical releases

- Do not rename, overwrite, or replace any existing release ZIP.
- Do not modify the frozen SudoSync 1.0.0 release or the `v1-stable` branch.
- The built-in updater accepts both the new
  `kodibridge-by-sudoizm-X.Y.Z.zip` pattern and historical
  `service.sudosync-X.Y.Z.zip` names. Keep that compatibility unless a
  separately reviewed migration explicitly removes it.
- Local ZIP installation validates the archive's internal add-on manifest and
  version; the external filename does not replace those checks.
- The repository has test workflows and one packaging tool. `tools/build_release_zip.py`
  builds the package from a git commit and `tests/test_release_package.py` runs it
  in CI on `HEAD`; there is no workflow that publishes a release. Inspect the archive
  before attaching it to a GitHub Release. Do not claim a release ZIP has been built
  or tested unless that work was actually performed.

## Building the package

```
python -I tools/build_release_zip.py --commit <tag or commit> --version X.Y.Z
```

The tool takes exactly the files git tracks under `service.sudosync/`, so nothing
from the working tree (caches, backups, unfinished edits) gets in. One commit
gives the same ZIP on the same Python and zlib: sorted names, the commit time as
the file time, no data of the building machine. The result is checked before it
is written: everything under `service.sudosync/`, no folder entries, `addon.xml`
with the requested version, no Windows line endings in text files, every `.py`
compiles. The output goes to `dist/` (ignored by git) together with
`kodibridge-by-sudoizm-X.Y.Z.zip.sha256`. Without `--commit` the package is built
from `HEAD`; uncommitted changes are not part of it.

## Release checklist

1. Confirm the version in `service.sudosync/addon.xml`, both READMEs and the top
   of `service.sudosync/CHANGELOG.md` (the packaging test refuses to disagree).
2. Run the tests: `python -m compileall -q service.sudosync tests tools` and
   `python -m unittest discover -s tests`.
3. Build the ZIP from the tagged commit:
   `python -I tools/build_release_zip.py --commit <tag> --version X.Y.Z`.
4. Inspect the archive contents and confirm `addon.xml` declares the same
   version and ID `service.sudosync`.
5. Take the SHA-256 digest from the `.sha256` sidecar; it names the ZIP and
   contains the digest of that exact file.
6. Attach the new assets (ZIP and sidecar) to the matching GitHub Release
   without altering historical release assets, and put the digest in the
   release notes.
7. Run the updater unit tests, including coverage for both branded and legacy
   ZIP filenames.
