# Batch Audio Downloader

**Paste links → choose a folder → Download All → get MP3 files.**

A free, open-source Windows app that downloads the audio of many YouTube videos at once and
saves it as MP3, with tags and cover art. It runs entirely on your PC: no account, no ads, no
subscription, no server.

[![CI](https://github.com/Klewen/batch-audio-downloader/actions/workflows/ci.yml/badge.svg)](https://github.com/Klewen/batch-audio-downloader/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

![Batch Audio Downloader while downloading](docs/screenshots/04-downloading.png)

> **Only download content you have the right to download**, for example your own uploads or
> videos published under a Creative Commons license. The app does not support DRM-protected,
> private, members-only or paid content, and contains nothing that circumvents access controls.

## Features

- **Batch input**: paste any number of links (one per line), use **Paste**, import a
  `.txt` file, or drop a file onto the text box. A live counter shows links, duplicates and invalid lines.
- **Links**: videos, Shorts, YouTube Music, `youtu.be` links and **playlists**. A playlist expands into its videos.
- **One click**: **Download All** (F5) queues everything and downloads several links in parallel
  (1–8, default 3).
- **MP3 quality**: *Auto (match source)* picks the bitrate that preserves the source quality
  (usually 256 kbps), or choose 128 / 192 / 256 / 320 kbps. Untick **Convert to MP3** to keep the
  original audio as `.m4a` without re-encoding.
- **Tags and cover art**: title, artist, album and year when available, with the thumbnail
  embedded as square cover art.
- **Clean file names**: characters that Windows doesn't allow in file names are replaced, long names are shortened, and
  files with the same name are never overwritten (`Song (2).mp3`).
- **No duplicates**: duplicate links are detected when you add them. Videos already downloaded to
  the folder are skipped, recognized by history or by the tags of the existing file.
- **Full control**: per-row status, progress, speed, ETA and error message. **Pause**, **Resume**
  and **Cancel** the queue. **Retry** single rows or all failed rows.
- **Resilient**: temporary errors are retried automatically. When the internet drops, downloads
  wait for it and continue. Every MP3 is decoded once to make sure it is complete and playable.
- **Nothing gets lost**: if the app is closed (or crashes) during downloads, the unfinished links come back next
  time and partial downloads resume.
- **Export failed links** to a `.txt` file that can be imported again later.
- **History** of all downloads with search, and settings that are remembered.
- **Self-maintaining**: one-click installation of FFmpeg and Deno, and an in-app yt-dlp updater
  for when YouTube changes something.
- **Classic desktop layout**: menu bar, toolbar, a dense queue table (movable and hideable
  columns) and a status bar with counters. Dark and light themes (**View → Theme**). The window never freezes
  while downloading.

| Finished queue | Light theme |
|---|---|
| ![Finished](docs/screenshots/06-finished.png) | ![Light theme](docs/screenshots/11-light-theme.png) |
| **Settings** | **History** |
| ![Settings](docs/screenshots/09-settings.png) | ![History](docs/screenshots/10-history.png) |

## Download

Get the latest version from the [Releases page](https://github.com/Klewen/batch-audio-downloader/releases):

| File | What it is |
|---|---|
| `BatchAudioDownloader-<version>-Setup.exe` | **Recommended.** Windows installer (no admin rights needed). Includes FFmpeg and Deno, so it works right away. |
| `BatchAudioDownloader-<version>-Portable.exe` | Single-file portable app, nothing to install. On first use it offers to download FFmpeg and Deno (about 125 MB) with one click. |

Requirements: Windows 10 or 11 (64-bit) and an internet connection. Python is **not** needed.

The executables are not code-signed, so Windows SmartScreen may show *"Windows protected your PC"*.
Choose **More info → Run anyway**. You can verify the files with `SHA256SUMS.txt` from the release.

## How to use

1. **Paste links** into the **Links** box: one per line, or use **Paste** / **Import** on the toolbar.
2. **Choose the output folder** with **Browse...** or **Choose Folder** (your Music folder is the default).
3. Optionally set **Quality**, **Concurrent downloads** and the checkboxes (skip existing files,
   embed metadata, convert to MP3).
4. Click **Download All** (or press **F5**). Each link gets its own row with status, progress, speed,
   ETA, output file and message.

While downloading you can **Pause**, **Resume** or **Cancel** from the toolbar, keep adding links,
or change the number of concurrent downloads. Right-click a row (or use **Edit**) to retry, cancel,
remove, copy the link or open the file. Failed rows have a small retry button at the end of the row.
**File → Export Failed Links** saves the links that didn't work. Right-click the table header to
show or hide columns.

| Shortcut | Action |
|---|---|
| F5 / Ctrl+Enter | Download All |
| F6 / F7 | Pause / Resume |
| Ctrl+Shift+V | Paste links from the clipboard |
| Ctrl+O / Ctrl+E | Import links / Export failed links |
| Ctrl+R | Retry failed |
| Ctrl+C, Del, Ctrl+A (in the queue) | Copy links, remove rows, select all |
| Ctrl+H / Ctrl+, | History / Settings |

On the first start the app checks for FFmpeg (audio conversion) and Deno (a JavaScript runtime
that yt-dlp needs for YouTube). If one is missing, an info bar offers **Install Components...**.
It downloads them from their official GitHub releases, checks the SHA-256 checksums and installs
them for your user only.

![Installing components](docs/screenshots/02-install-components.png)

### Error handling

| Situation | What happens |
|---|---|
| Invalid or non-YouTube link | Shown as a failed row ("Not a YouTube link"). The other links still run. |
| Removed, private, age-restricted, members-only, DRM or live video | Failed row with a clear reason. Not retried automatically. |
| Internet connection lost | Rows wait ("Waiting for network") and continue automatically when it is back. |
| Temporary YouTube/server/conversion error | Retried automatically with increasing delays (default 3 retries). |
| App closed during downloads | You're asked to confirm. Unfinished links come back next time and partial downloads resume. |
| Not enough disk space / no write permission | The queue pauses with an explanation. Fix it and press **Resume**. |
| Invalid characters, very long names, existing file with the same name | Names are cleaned, shortened to fit Windows path limits, and numbered instead of overwritten. |
| FFmpeg conversion error, incomplete or corrupt MP3 | Detected by decoding the file, then deleted and retried. |
| yt-dlp outdated (YouTube changed) | A banner suggests **Update yt-dlp**. The new engine is downloaded and used after a restart. |

### Where things are stored

`%LOCALAPPDATA%\BatchAudioDownloader\` contains `settings.json`, `history.db` (SQLite),
`session.json` (unfinished queue), `logs\app.log`, `components\` (FFmpeg/Deno installed by the
app) and `engine\` (updated yt-dlp). Uninstalling the app leaves this folder in place, so delete it to
remove your history and settings.

## Run from source

Requires Python 3.12 or newer (3.14 recommended) on Windows.

```powershell
git clone https://github.com/Klewen/batch-audio-downloader.git
cd batch-audio-downloader
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
pip install --no-deps -e .
python -m batch_audio_downloader
```

The app offers to install FFmpeg and Deno on first start. If FFmpeg/ffprobe or Deno (or
Node.js ≥ 22) are already on your `PATH`, those are used instead.

## Build the EXE and installer

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build.ps1
```

The script installs the pinned dependencies, runs the tests, downloads FFmpeg and Deno into
`build\tools` and builds both executables with PyInstaller. It self-tests them, compiles the
installer with [Inno Setup 6](https://jrsoftware.org/isinfo.php) (`winget install JRSoftware.InnoSetup`)
and writes checksums. The results are in `dist\`:

- `BatchAudioDownloader-<version>-Portable.exe`
- `BatchAudioDownloader-<version>-Setup.exe`
- `BatchAudioDownloader\` (folder build used by the installer) and `SHA256SUMS.txt`

Options: `-SkipTests`, `-SkipInstaller`.

**GitHub Actions** (`.github/workflows/ci.yml`) lints and tests every push and pull request,
builds both executables on Windows and uploads them as artifacts. Pushing a tag like `v1.0.0`
also publishes a GitHub Release with the files attached.

## Tests

```powershell
python -m pytest -q                     # unit, queue and UI tests (offline)
python -m pytest -q --run-network       # + real downloads of Creative Commons videos
python scripts/e2e_gui.py --fresh       # drives the real window: install, download, pause, cancel, resume...
```

## How it works

| Part | Technology | Why |
|---|---|---|
| UI | PySide6 (Qt 6) widgets: QMainWindow, menus, toolbar, group boxes, model/view table; Fusion style with dark/light palettes | Classic desktop look, fast, LGPL, good Windows support |
| Downloading | [yt-dlp](https://github.com/yt-dlp/yt-dlp) + yt-dlp-ejs + Deno | The best-maintained downloader; updates often when YouTube changes |
| Conversion and tags | FFmpeg (LGPL build) | Reliable MP3 encoding (LAME), tags and cover art |
| Storage | SQLite (history), JSON (settings, session) | Built into Python, no server |
| Packaging | PyInstaller + Inno Setup | Single-file portable EXE and a standard installer |

Downloads run on worker threads managed by a `QueueManager` that limits concurrency. Workers
report progress through Qt signals, so the window stays responsive. Each video is downloaded to
a hidden temporary folder inside the destination, converted, tagged, verified, and only then
moved to its final name. See [CONTRIBUTING.md](CONTRIBUTING.md) for a code tour.

## Known limitations

- Windows only (the code is mostly portable, but packaging and paths target Windows).
- Only YouTube links. Channel pages are not supported (use playlists).
- Content that needs signing in (private, age-restricted, members-only) is intentionally not supported.
- YouTube may rate-limit very large batches ("confirm you're not a bot"). The app waits and retries, and
  lowering the parallel downloads helps.
- When YouTube changes its site, downloads may fail until yt-dlp is updated (**Settings → Update yt-dlp**).
- The executables are not code-signed.

## License

MIT, see [LICENSE](LICENSE). Third-party components and their licenses are listed in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
