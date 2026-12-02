# FileMind

A local-first, native Windows file manager built with Python and PySide6. **Status: Phase 1 of 6 — interface complete, running on sample data.**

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
app/database/           models (dataclasses) now; SQLite + FTS5 in Phase 2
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
| 1 | Architecture, design system, window, all 8 pages, settings persistence | **Done (sample data)** |
| 2 | Scanner, categorizer wiring, SQLite, live dashboard | Not started |
| 3 | Duplicate detection, FTS5 search, file inspector (hash, EXIF, PDF) | Not started |
| 4 | Organizer execution + undo, bulk operations | Not started |
| 5 | Real analytics, performance, wider tests | Not started |
| 6 | PyInstaller, .ico, installer | Not started |

Controls for unfinished features are disabled and say which phase delivers them.
