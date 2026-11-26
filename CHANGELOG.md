# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project
uses [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-11-26

### Added
- Batch download of YouTube audio as MP3: paste many links (or import a `.txt` file), pick a
  folder, press **Download All**.
- Video, Shorts, Music and `youtu.be` links, plus playlist links (expanded into their videos).
- Live link counter with duplicate and invalid-link detection.
- Quality choice: Auto (matches the source, usually 256 kbps), 128, 192, 256 or 320 kbps.
- Artist, title, album and date tags, and the thumbnail embedded as (square) cover art.
- Configurable parallel downloads (1–8, default 3) on worker threads. The UI never blocks.
- Pause, Resume and Cancel for the whole queue. Retry, cancel or remove individual rows.
- Automatic retries with backoff for temporary errors. Downloads wait for the internet
  connection to come back instead of failing.
- Skips videos that were already downloaded to the same folder (from history, or by reading
  the tags of existing files). Same-name files are never overwritten.
- Export of failed links to a re-importable `.txt` file.
- Download history (SQLite) with search.
- Remembers the destination folder, quality, parallel downloads, window layout and other settings.
- Unfinished downloads are restored after closing or crashing, and partial downloads resume.
- Every MP3 is decoded once after conversion, so incomplete or damaged files are detected and retried.
- Friendly messages for invalid links, removed/private/age-restricted/members-only/DRM videos,
  network problems, missing disk space, missing write permission, long paths, FFmpeg
  errors and outdated yt-dlp versions.
- One-click installer for FFmpeg (LGPL build) and Deno, verified with SHA-256 checksums.
- In-app yt-dlp updater (official zipimport build, checksum verified, used after restart).
- Classic desktop-utility interface: menu bar (File, Edit, Tools, View, Help), toolbar, compact
  group boxes, a dense queue table (#, Title, Status, Progress, Speed, ETA, Output, Message) with
  movable/hideable columns, and a status bar with counters. Dark (default) and light themes.
- "Convert to MP3" option. When unticked, the original audio is saved as M4A without re-encoding.
- Keyboard shortcuts for all main actions.
- Portable single-file EXE and Inno Setup installer (bundles FFmpeg and Deno).
- GitHub Actions workflow: lint, tests, Windows build, release on version tags.
