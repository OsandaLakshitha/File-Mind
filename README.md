# FileMind

A local-first, native Windows file manager built with Python and PySide6. **Status: Phase 4 of 6 — everything in the sidebar is now real. Phase 5 (analytics polish, performance) and Phase 6 (packaging) remain, plus the theme/appearance pass.**

## Run

```bash
python -m venv .venv && .venv\Scripts\activate     # Windows
pip install -r requirements.txt
python main.py
python -m pytest tests                              # core logic tests (no GUI needed)
```

## Architecture

```
main.py                 entry point: logging, theme, QApplication, MainWindow
app/core/               pure logic, NO Qt imports (categorizer, storage_analyzer; scanner, duplicates, search, organizer later)
app/database/           SQLite (WAL, versioned migrations); FTS5 content index arrives in Phase 3
app/workers/            QThread/QRunnable wrappers around core jobs (Phase 2+), cancellable
app/ui/theme.py         design tokens, ThemeManager, global QSS
app/ui/icons.py         line-icon set rendered from SVG, recoloured per theme
app/ui/components/      widgets, charts, sidebar, page scaffold
app/ui/pages/           one module per navigation item
app/utils/              config (JSON settings), logger, helpers, sample_data (temporary)
```

Rules: `core` never imports Qt; the UI never touches the filesystem directly; heavy work runs in `workers` and reports through signals.

## Design system

* **Type** Segoe UI Variable (system fallback), 13 px base, 22 px page titles, weights 400/500/600 only.
* **Colour** neutral surfaces + one accent (blue). Category hues are muted and shared by both themes. Tokens live in `theme.py`.
* **Shape** 8 px controls, 12 px cards, 1 px borders instead of shadows. No gradients.
* **Motion** 130–200 ms ease-out: sidebar hover/selection, page fade, switch toggle, chart entrance. Nothing loops.
* **Icons** one 24-px line set, 1.7 px stroke. No emoji.

## Phase status

| Phase | Scope | State |
|---|---|---|
| 1 | Architecture, design system, window, all 8 pages, settings persistence | **Done** |
| 2 | Scanner, categorizer wiring, SQLite, live dashboard | **Done** |
| 3 | Duplicate detection, FTS5 search, file inspector (hash, EXIF, PDF) | **Done** |
| 4 | Organizer execution + undo, bulk operations | **Done** |
| 5 | Real analytics, performance, wider tests | Not started |
| 6 | PyInstaller, .ico, installer | Not started |

Controls for unfinished features are disabled and say which phase delivers them.

## Phase 2 notes

* **Scanner** (`app/core/scanner.py`): iterative `os.scandir` walk; never follows symlinks or junctions (other Windows reparse points such as OneDrive files are ordinary files); skips Windows system-attribute entries and protected folders (Windows, Program Files, ProgramData, Recycle Bin, System Volume Information); honours Settings → Scanning exclusions; inaccessible folders are counted, not fatal; cancellable.
* **Incremental**: each batch is compared with the database by size and modified time. Only new/changed rows are written. Files missing from a *completed* scan of a folder are removed from the index; a cancelled scan removes nothing.
* **Database** (`~/AppData/Roaming/FileMind/filemind.db`): `files` and `scans` tables, per-thread connections, parameterised queries only, whitelisted sort keys. Scan history feeds the storage trend.
* **UI**: scans run in `ScanThread`; progress is throttled to ~10 Hz; the All Files table pages rows from SQL (500 at a time).
* **Not yet**: file-system watching (watchdog) — Phase 5.

## Phase 3 notes

* **Duplicates** (`core/duplicate_detector.py`): group by size → fingerprint (first+last 64 KB) → SHA-256 only for survivors. Hashes are cached with the file's size and modified time, so a re-run skips unchanged files and any edited file loses its hash. Empty files are never reported.
* **Safety**: the UI cannot tick every copy of a group; `build_removal_plan` re-checks the disk (every file in the plan and every copy that stays must still exist unmodified) before the review dialog; removal is Recycle Bin only (`send2trash`) with no permanent-delete fallback; the database is updated only for files that were actually moved.
* **Content search** (`core/extractors.py`, `core/content_indexer.py`): PDF (pypdf), DOCX (zip + regex, no XML parser) and TXT/MD/CSV only; size-limited by Settings; encrypted, binary or scanned files are recorded as skipped. User queries are reduced to quoted tokens before reaching FTS5.
* **Inspector**: SHA-256 and metadata (image size, EXIF camera/exposure, GPS *presence* only, PDF pages/title/author) load in worker threads and are cancelled when the selection changes.
* **Database** migration 2 adds `file_hashes`, `content_index` and the `content_fts` FTS5 table; Phase 2 databases upgrade in place.

## Phase 3.1 fixes

* **OneDrive / cloud folders**: previously *every* Windows reparse point was skipped, which silently dropped OneDrive-managed files. Now only symlinks and junctions are skipped. Online-only placeholders are listed (name, size, dates) but never opened, hashed or indexed, so FileMind can never trigger a download.
* **Missing packages are no longer silent**: a startup banner, Settings → Application → Components, the Smart Search index line and the Recycle Bin step all name the missing package and the exact `pip install` command. PDFs skipped only because `pypdf` was missing are retried automatically after it is installed.
* **Duplicate search** reports what it did (files with matching sizes, online-only files not read, unreadable files) and shows per-file hashing percentage.

## Phase 3.2

* **Same video, different files** (`core/video_matcher.py`, `core/media.py`): Duplicates → *Similar videos*. FileMind reads each video's length and size with ffmpeg, then — only for videos whose length matches another's (±2 s or 2 %) — compares small fingerprints of six frames taken at fixed fractions of the runtime. Different names, containers, resolutions and bitrates still match; different episodes and black/flat frames do not. Results are cached in SQLite. Nothing is modified; removal uses the same verified plan, Recycle-Bin-only path and confirmation as identical files, plus an extra acknowledgement because these files aren't byte-identical.
* ffmpeg is taken from the system PATH or the `imageio-ffmpeg` package (`python -m pip install imageio-ffmpeg`). Phase 6 packaging must bundle that binary.
* Fixed: *Calculate SHA-256* raised `OverflowError` for files over 2 GB (a 32-bit Qt signal carried byte counts).

## Phase 4 notes

* **Smart Organizer** (`core/organizer.py`, `ui/pages/organizer.py`): lists the *top level* of a folder and proposes a destination subfolder per file (folder names come from Settings → Organization). Folders, links, system files, temp/unfinished downloads and files touched in the last minute are ignored. Nothing is pre-approved; you tick rows, confirm a summary, and only then does anything move.
* **Never overwrites** (`core/operations.py`): `safe_move`/`safe_copy` refuse to replace an existing file (POSIX uses an atomic hard-link step, Windows relies on `rename` failing); conflicts get a visible rename (`name (2).ext`) or are skipped, per Settings. A file that changed after the preview is left alone. Cross-volume moves are copy → verify size → delete.
* **Everything is logged and undoable**: each success is written to the `operations` table as it happens, so a cancelled batch can still be undone. Undo moves files back newest-first, refuses files modified since, never clobbers (a taken spot gets `name (restored).ext`), removes only folders FileMind created, and trashes copies it made. Deletion is Recycle-Bin-only and is *not* undoable here — restore from the Recycle Bin.
* **Bulk actions** (All Files → select rows): Rename (find/replace, prefix/suffix, numbering, capitals; live preview; blocked while any name is invalid or conflicting), Move to, Copy to, Category (manual categories survive rescans; "Reset to automatic"), Delete (preview → Recycle Bin).
* Renaming `a→b` where `b` is another selected file is refused (no name swaps), which keeps every rename safe to apply in any order.
* Clearing the index (Settings → Privacy) keeps the operation history so undo still works.

## Phase 4.1

* **Fixed**: clicking a category tile raised `AttributeError: 'NoneType' object has no attribute 'deleteLater'` (a layout item's `widget()` was read three times and is `None` after the first `setParent(None)`).
* New `tests/test_pages_smoke.py` opens every page, clicks every category tile, selects rows, searches, switches modes and the theme, and fails on *any* unhandled exception.
* **Smart Organizer** now explains itself: what it does, how many files go where, and — when it finds nothing — why (it only sorts loose files directly inside the chosen folder, not inside subfolders). Long notices now wrap instead of widening the page.

## Phase 4.2

* **Smart Organizer folder**: the Organizer used to read its folder once at startup from Settings, independent of what you scanned, and its "Move to" column showed only `Documents\` (which looks like your Windows Documents folder). Now it defaults to the folder you scanned most recently, shows the folder in a selector at the top (recent scans, the Settings default, or any folder you choose), re-checks every time the page is opened, shows full destinations (`<folder>\Documents\`) and states in the confirmation that subfolders are created *inside* that folder. History rows have a **Show** button that opens the result in Explorer.
* Regression tests (`tests/test_organizer_folder.py`) reproduce the reported setup — a "Documents" parent with its own loose files, a test folder inside it, and a wrong Settings default — and assert that sorting touches only the scanned folder.
