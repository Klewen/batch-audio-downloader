# Contributing

Thanks for your interest in improving Batch Audio Downloader! Bug reports, ideas and pull
requests are welcome. This page explains how the code is organised and the conventions to follow.

## What this is

A Windows desktop app (Python 3.12+ / PySide6) that downloads the audio of many YouTube videos
and saves it as MP3, using yt-dlp for downloading and FFmpeg for conversion. Everything runs
locally: no accounts, no servers, no paid APIs.

## Layout

```
src/batch_audio_downloader/
  app.py              entry point: logging, engine setup, QApplication, CLI flags
  engine.py           imports yt-dlp; prefers an updated zipimport build from the data dir
  paths.py            data/settings/log/component locations (%LOCALAPPDATA%\BatchAudioDownloader)
  selftest.py         headless build check (--self-test REPORT.json [--url URL --out DIR])
  core/               UI-independent logic (only queue.py imports Qt, for signals/timers)
    urls.py           link parsing, normalisation, duplicate detection
    filenames.py      Windows-safe names, MAX_PATH budget
    downloader.py     AudioJob / PlaylistJob (worker threads), NameRegistry, temp files
    queue.py          QueueManager: scheduling, concurrency, pause/cancel, retries, network wait
    errors.py         error classification -> friendly message + retry policy
    media.py          bitrate choice, tag guessing, ffprobe/ffmpeg verification
    deps.py           finding FFmpeg/FFprobe and a JS runtime (Deno or Node >= 22)
    installer.py      downloading FFmpeg / Deno / yt-dlp updates from GitHub releases
    history.py        SQLite history; settings.py JSON settings; session.py unfinished queue
  ui/                 Qt widgets (main_window.py, dialogs, table model, delegates, theme)
  resources/          icons (icon.svg is the source; run scripts/make_icon.py for icon.ico/png)
tests/                pytest + pytest-qt (network tests are opt-in)
packaging/            PyInstaller spec, Inno Setup script, entry.py
scripts/              build.ps1, make_icon.py, e2e_gui.py
```

## Commands

```powershell
python -m venv .venv; .venv\Scripts\activate
pip install -r requirements-dev.txt; pip install --no-deps -e .
python -m batch_audio_downloader                         # run the app
python -m pytest -q                                      # offline tests
python -m pytest -q --run-network                        # + real downloads (needs FFmpeg + Deno)
python -m ruff check src tests scripts                   # lint
python scripts/e2e_gui.py --fresh                        # full GUI journey with real downloads
powershell -ExecutionPolicy Bypass -File scripts\build.ps1   # build EXE + installer
```

The network tests and `e2e_gui.py` find FFmpeg/Deno in `build/tools` (created by the build
script, or by `python -m batch_audio_downloader.core.installer fetch-tools --dest build/tools`).

## Guidelines

- **Never block the UI thread.** Network, yt-dlp and FFmpeg work runs in worker threads. Workers
  communicate only through `QueueManager`'s private `_Bridge` signals (queued connections).
- **One failing link must never stop the others.** Raise `AppError(kind, message)` for expected
  failures; `errors.classify()` maps everything else. Add new yt-dlp error texts to
  `errors._PATTERNS` with a test in `tests/test_errors.py`.
- **Do not import `yt_dlp` at module level** in code that runs before `engine.setup_engine()`
  (the updater relies on controlling which copy gets imported).
- **Licensing:** the app's code is MIT. Do not add GPL dependencies to the bundled app
  (mutagen is deliberately excluded in the spec). Use the LGPL FFmpeg build. Update
  `THIRD_PARTY_NOTICES.md` when dependencies change.
- **Legal scope:** only content the user may download. Do not add cookie import, sign-in,
  DRM/paywall circumvention, age-gate bypasses or similar features.
- UI text is English and short. The look is a classic desktop utility (think qBittorrent/OBS):
  menu bar + toolbar + group boxes + dense table + status bar, 9 pt font, 1 px borders, small
  paddings, no cards/gradients/large headings. Colours come only from `ui/theme.py` (dark and light
  `Theme` objects); toolbar icons from `ui/icons.py`. New actions belong in a menu and, if frequent,
  the toolbar, with a keyboard shortcut.
- Subprocesses must use `core.proc.run_hidden` (no console windows in the windowed build).
- Keep `CHANGELOG.md` updated and bump `__version__` in `src/batch_audio_downloader/__init__.py`
  and `pyproject.toml` together.

## Pull requests

1. Fork the repository and create a branch for your change.
2. Run `python -m ruff check src tests scripts` and `python -m pytest -q` before opening the pull request.
3. Describe what changed and how you tested it. Add tests for new behaviour.
