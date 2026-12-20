**English** | [Polski](README.pl.md)

---

> [!NOTE]
> **Production Release (KodiBridge by Sudoizm 2.5.1):**
> KodiBridge by Sudoizm 2.5.1 is the **production release** of the v2 architecture featuring journaled synchronization, KodiBridge ID for private videos and local networks, single-active-Kodi session guard, and cross-device version enforcement. The legacy **SudoSync 1.0.0** line remains available on the read-only branch [v1-stable](https://github.com/BreakTechEu/KodiBridge-by-Sudoizm/tree/v1-stable).
> Both releases are available in the **[Releases](https://github.com/BreakTechEu/KodiBridge-by-Sudoizm/releases)** section.

# KodiBridge by Sudoizm

A lightweight background service add-on for Kodi that provides automatic, two-way synchronization of watch states, resume points, user ratings, and last-played timestamps across multiple Kodi instances in the same local network — without requiring an external MySQL/MariaDB server.

Synchronization relies on a shared network directory (SMB, NFS, or local share) and safe JSON-RPC API calls.

---

## Key Features

- **No Dedicated Database Required:** Uses a shared network path accessible by your devices (NAS, local PC, or network share).
- **Safe & Non-Destructive:** Interacts exclusively through Kodi's official JSON-RPC API. It never touches or locks internal SQLite files (`MyVideos*.db`) directly.
- **Single Synchronization Engine:** All synchronization runs through one engine (v2: snapshots, transaction journal, recovery). The legacy 1.x engine is no longer used; old 1.x files on the NAS are left untouched.
- **Single Active Kodi Guard:** An active session lease (`active_kodi_lock.json`) ensures only one Kodi instance runs KodiBridge in the shared network at a time, preventing concurrent write conflicts. At startup the lease is checked first (read-only), before anything is written to the shared folder. Lease age is measured by the NAS clock, an unreadable lease stops the start after a few retries, and two Kodi started at the same moment are detected right after the lease is written.
- **Robust Conflict Model:** Each synchronized field maintains its own logical version (Lamport clock) and client history, preventing race conditions, feedback loops, and desynchronization due to drifting client clocks. Atomic file locking safeguards the shared NAS state.
- **Choice on Conflicting Edits:** When the same field was changed on two Kodi devices so that neither change is newer (e.g. play count 1 on one and 2 on the other), KodiBridge shows a table: rows are the fields that differ, columns are the devices. You pick the correct value in each row (values from different devices can be combined), and the choice is saved as the newest, so it reaches every Kodi. The table works with mouse, keyboard and remote. The dialog appears once the conflict is detected; during playback it waits until the video stops. "Later" postpones the question until the next Kodi start; it can be opened at any time with "Resolve conflicts" in the add-on settings. After that click a progress bar in the screen corner shows that the check is running (with a large library on a slow NAS it can take several minutes) and stays until the result: the conflict table or "No conflicts to resolve". Until a choice is made, that field is not synchronized; all other fields keep working.
- **Optimized for Android TV & Streaming Devices:** Every sync cycle rebuilds the local snapshot and publishes it only when it changed, which also covers platforms where Kodi occasionally fails to trigger `OnUpdate` or `OnStop` notifications.
- **Scraper & NFO Quarantine:** Newly scanned library items and NFO imports receive older internal versions to prevent accidental overwrites of existing shared playback progress.
- **KodiBridge ID & Partial Library Support:** Automatically assigns and securely injects random unique identifiers (UUIDs) into `.nfo` files for all video items in the library as an independent, parallel local-network identifier (regardless of external IMDb/TMDb/TVDb IDs), skipping only files that already possess a KodiBridge ID. In `.nfo` files the KodiBridge ID is stored as `<uniqueid type="kodibridge">`. The sequential IDs of versions up to 2.2.11 (`<uniqueid type="sudosync">`) are ignored, both in `.nfo` files and in the Kodi database. Upon finishing a video library scan, the background service assigns missing IDs with full NAS concurrency locking and immediately publishes an updated v2 snapshot to the NAS. When no `.nfo` file needs a new ID this happens silently; otherwise the same progress window as the manual action is shown (with a Cancel button), because every changed item is refreshed in the library and the lists behind the window would flicker. A manual assignment started while another one is running says so instead of closing silently. Each Kodi creates IDs on its own, without a shared counter, so Kodi instances with different library scopes (partial vs. full NAS access) can index and synchronize without collisions; other Kodi devices read the IDs from the shared `.nfo` files. Every changed `.nfo` gets a backup (`.bak`, or `.assign-<date>.bak` when one already exists, never overwriting it), and the rollback record is saved before the file changes, so interrupted work never leaves a file with a new ID and no trace of it. Rolling back takes the same lock as assigning.
- **KodiBridge ID Coverage in the Status Window:** The status window shows how many movies and episodes of this Kodi have a KodiBridge ID and points out problems: items without an ID, duplicate IDs, external IDs shared by items lacking a KodiBridge ID, and unreadable .nfo files. For each problem it names only where to look: the movie, or the series and season (no paths, no repair hints). Examples with paths are written to the Kodi log. A media file listed twice in the Kodi library under paths differing only in letter case, in user credentials in the URL (`smb://user:password@host/...`) or in the `\\host\share` versus `smb://host/share` form is reported separately, not as a duplicate ID. Two different files with the same KodiBridge ID that also share an external ID (IMDb/TMDb/TVDB/Trakt) and differ in none are copies of one video (e.g. on a local disk and on the NAS): they are not a duplicate ID, the duplicate repair leaves them alone, and synchronization treats them as one item, so watching either copy marks both, on every Kodi. When something is missing, KodiBridge shows an on-screen notification at Kodi start and whenever the problem counts change (not while a library scan and the ID assignment after it are running). When synchronization stops because of an error, KodiBridge shows the window "BŁĄD KodiBridge – synchronizacja wstrzymana" (error: synchronization stopped) with the path of the Kodi log (kodi.log) on this device, noting that the log can be analysed by your own AI or sent to the author (with a warning that GitHub issues are public). When the cause is known and the add-on has a tool that fixes it, the window names the cause and where to find the repair. At the same moment a copy of kodi.log is saved in the `logs` folder of the shared `.KodiBridge/` folder on the NAS (`kodi-<device name>-<date-time>.log`, the 10 newest per device are kept) and the window shows its path; on Android this is the only practical way to reach the log. It is shown once per cause, until the next successful synchronization, and not during playback. When there is no problem, KodiBridge stays silent: changes received from other Kodi devices are no longer announced.
- **Visible Background Work:** After a library scan, during synchronization and while the snapshot is saved, a progress bar in the screen corner names the current step and shows how many movies and episodes have been read (e.g. "episodes 800/1200") with a percentage. Each step reads the `.nfo` files from the NAS, so with a large library on a slow NAS it can take minutes. The Kodi log records how long every step took ("Stage '...' finished after ... s"). Synchronization waits until Kodi has finished scanning and cleaning the video library; a cycle that was already running when a scan started stops and runs again afterwards. After a scan or clean the `.nfo` files are read from the NAS again once; the check after the scan and later cycles use the identifiers read then. Closing Kodi in the usual way stops the current step; the next start recovers it. "Exit Kodi when KodiBridge finishes" in the settings (or the Estuary Exit button changed with `docs/estuary-safe-quit.patch`) waits for the step to end and can be cancelled.
- **Repair of Duplicate KodiBridge IDs:** The "Repair duplicate KodiBridge IDs" button in the settings gives new KodiBridge IDs to library items that share one KodiBridge ID (episodes of one multi-episode file are not duplicates). In each group one item keeps its ID: the one another Kodi already synchronizes under this ID (matched by IMDb/TMDb/TVDB/Trakt ID in the snapshots on the NAS), otherwise the first by file path (only snapshots of other Kodi devices count; when several items are known under one ID, the one known to most devices keeps it and the summary warns about it). New IDs are random UUIDs. Each changed `.nfo` is backed up as `.repair.bak` (never overwriting an older backup), the rollback record is saved before the file changes, the summary lists every change, and "Rollback last assigned IDs" can undo the repair. Other Kodi devices learn about the change from `system/config.json`, read the `.nfo` files again and keep the synchronized history of the items with a new ID.
- **Media Matching:** When the network KodiBridge ID option is enabled, items are matched between Kodi devices only by KodiBridge ID. With the option disabled (e.g. without write access to the NAS) the add-on works without KodiBridge ID: it matches items only by IMDb/TMDb/TVDb/Trakt identifiers, does not use KodiBridge IDs written to `.nfo` files earlier, assigns nothing and does not report missing IDs. Items without an external identifier are then skipped, and items sharing one external identifier (e.g. two versions of a movie) are not synchronized and are pointed out in the status window. The option can be switched at any time; the mode changes with the next sync cycle. When an item gets a new KodiBridge ID (e.g. after another program rewrote its `.nfo` file), it keeps its history if nothing but the KodiBridge ID changed and the old ID is no longer in the library. This also applies to a video with several files or an episode in several parts when only one of several remembered items with the same external identifiers is missing from the library. When it cannot be told which item a file with a new ID replaces, it becomes a new item and takes its state from the other Kodi devices instead of stopping the synchronization. Items are never matched by title.
- **Interface languages:** All windows, notifications, the status window, the setup wizard and the settings are available in English and Polish. Kodi picks the language (Settings → Interface → Regional); for a language without a translation Kodi shows the English texts. The texts live in `resources/language/*/strings.po`, so another language is one new file. The Kodi log is not translated.
- **Network ID vs UI Alias:** Distinctly separates internal network identifiers from user-friendly UI aliases to keep network mapping robust while displaying readable names.
- **GitHub Releases & Version Guard:** Checks GitHub Releases once per day (with explicit user consent), supports manual ZIP installation, and enforces a minimum add-on version (`min_addon_version` in `SudoSync.cfg`) across all Kodi devices in the network; a newer version recorded by another Kodi triggers the update prompt immediately.
- **Journaled Sync:** Network sync gracefully handles partial Kodi API errors with an incremental journaling system, allowing for safe recovery. If an item changed in Kodi after an interrupted write, recovery keeps the current Kodi value, skips the item without writing and continues (the same for an item removed from the Kodi library after the interruption), so an interrupted write never blocks synchronization permanently. Only the Kodi that started an operation may finish or roll it back. If another Kodi stopped abnormally in the middle of one (e.g. Kodi killed by Android), its unfinished operation blocks synchronization on the other devices: KodiBridge then names that device and the start time of the operation in a window and asks to start Kodi on it for about 2 minutes and close it from the Kodi menu. The window appears once per Kodi start, not during video playback. The operation is never taken over by another Kodi.
- **Strong File Limits:** Automatic file size and record count limits prevent Kodi memory exhaustion.

---

## Synchronized Attributes

- Watch state & play count (watched / unwatched),
- Exact playback resume position,
- Last played timestamp,
- User ratings (1–10).

---

## Installation & Setup

1. **Installation Package:**
   - **KodiBridge by Sudoizm 2.5.1 (Production):** Download `kodibridge-by-sudoizm-2.5.1.zip` from the **[Releases](https://github.com/BreakTechEu/KodiBridge-by-Sudoizm/releases)** section (recommended production release with v2 architecture and KodiBridge ID).
   - **SudoSync 1.0.0 (Legacy Stable):** Download `service.sudosync-1.0.0.zip` from the **[Releases](https://github.com/BreakTechEu/KodiBridge-by-Sudoizm/releases)** section.

2. **Install in Kodi:**
   - In Kodi, navigate to: *Settings -> Add-ons -> Install from zip file*.
   - Select the package archive.

3. **Configure Network Path & Identifiers:**
   - On first start, the KodiBridge wizard prompts you to choose a shared network folder (e.g. `smb://192.168.1.100/SharedFolder/`), creates `.KodiBridge/` automatically, and enrolls the device. Version 2.2.12 switches an existing `.SudoSync/` folder to a new `.KodiBridge/` folder next to it: network settings are carried over, synchronization state starts from scratch (watched status stays in each Kodi library), and older add-on versions are asked to update.
   - In add-on settings, you can set a friendly device name.

---

## Updating the Add-on

> [!IMPORTANT]
> **Safe Update & Network Version Guard:**
> KodiBridge includes a built-in update mechanism that protects network consistency:
> 1. **Automatic GitHub Releases Check (Once a Day):** KodiBridge checks the official GitHub Releases (`BreakTechEu/KodiBridge-by-Sudoizm`) once per calendar day, at the first Kodi start of the day (or just after midnight if Kodi keeps running). Silent background updates are disabled — when a newer release is found, KodiBridge prompts you for explicit consent before downloading and installing (you can also trigger the check manually in add-on settings).
> 2. **Update from Local ZIP File:** Add-on settings provide an option to browse and install a `kodibridge-by-sudoizm-X.Y.Z.zip` package directly from local storage or a network share. Existing historical releases keep their original filenames; the built-in updater accepts both the new KodiBridge filename and legacy `service.sudosync-X.Y.Z.zip` names.
> 3. **Network Minimum Version Guard (`min_addon_version` in `SudoSync.cfg`):** Whenever a Kodi device on the shared network runs a newer KodiBridge version, it records that version as `min_addon_version` in `SudoSync.cfg`. Another Kodi with an older version detects this at start-up or while running (within about a minute; during playback the prompt waits until the video stops) and immediately offers an update from GitHub Releases or a local ZIP, without waiting for the daily check. If the update is declined, KodiBridge does not synchronize that Kodi and asks again after the next Kodi start.

---

## Compatibility

> **Notice:** This plugin officially supports the two most recent **stable** major versions of Kodi (currently v20 Nexus and v21 Omega). Pre-release / RC builds of upcoming major versions (such as Kodi v22 Piers RC) are not yet officially verified. Older versions are no longer supported.

- Kodi v20 Nexus and v21 Omega.
- Multi-platform: Windows, Android / Google TV, Linux, CoreELEC / LibreELEC.

---

## License

This project is open-source software licensed under the [GPL-3.0-or-later](LICENSE) license.