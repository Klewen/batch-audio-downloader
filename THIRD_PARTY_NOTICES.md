# Third-party notices

Batch Audio Downloader itself is licensed under the MIT License (see `LICENSE`).
The distributed Windows builds (portable EXE and installer) also contain the third-party
software listed below. Each component keeps its own license; the full license texts are
available at the linked locations. Nothing in this project modifies these components.

## Bundled in every build

| Component | Version | License | Source |
|---|---|---|---|
| Python (CPython runtime) | 3.14 | PSF License 2.0 | https://www.python.org/ |
| Qt 6 (via PySide6-Essentials) | 6.12 | LGPL-3.0-only (also GPL-2.0/3.0) | https://download.qt.io/official_releases/qt/ |
| PySide6-Essentials, shiboken6 | 6.12.0 | LGPL-3.0-only (also GPL-2.0/3.0) | https://code.qt.io/cgit/pyside/pyside-setup.git/ |
| yt-dlp | 2026.11.23 | Unlicense (public domain) | https://github.com/yt-dlp/yt-dlp |
| yt-dlp-ejs | 0.8.0 | Unlicense; bundles astring (MIT) and meriyah (ISC) | https://github.com/yt-dlp/ejs |
| certifi | 2026.11.20 | MPL-2.0 (unmodified) | https://github.com/certifi/python-certifi |
| requests | 2.34.2 | Apache-2.0 | https://github.com/psf/requests |
| urllib3 | 2.8.0 | MIT | https://github.com/urllib3/urllib3 |
| charset-normalizer | 3.5.3 | MIT | https://github.com/jawah/charset_normalizer |
| idna | 3.20 | BSD-3-Clause | https://github.com/kjd/idna |
| Brotli | 1.2.1 | MIT | https://github.com/google/brotli |
| websockets | 17.4 | BSD-3-Clause | https://github.com/python-websockets/websockets |
| pycryptodomex | 3.24.2 | BSD-2-Clause and public domain parts | https://github.com/Legrandin/pycryptodome |
| PyInstaller bootloader | 6.22.3 | GPL-2.0-or-later **with the bootloader exception**, which allows distributing the bundled program under any license | https://github.com/pyinstaller/pyinstaller |

## Bundled in the installer, or downloaded on demand by the app

These programs run as separate processes. The portable EXE downloads them on first use
from their official GitHub releases into `%LOCALAPPDATA%\BatchAudioDownloader\components`.
The installer ships them in the `tools` folder.

| Component | License | Source |
|---|---|---|
| FFmpeg / FFprobe (LGPL "shared" build by BtbN/FFmpeg-Builds, includes LAME, Opus and other LGPL/BSD libraries) | LGPL-3.0-or-later (the build's own `LICENSE.txt` is installed next to `ffmpeg.exe`) | https://github.com/FFmpeg/FFmpeg and the build scripts at https://github.com/BtbN/FFmpeg-Builds |
| Deno (JavaScript runtime used by yt-dlp's YouTube challenge solver) | MIT | https://github.com/denoland/deno |

## Licensing notes

* **No GPL code in the app's own build.** yt-dlp optionally uses *mutagen* (GPL-2.0-or-later).
  This project does not need it: tags and cover art are written with FFmpeg. mutagen is
  explicitly excluded from the PyInstaller build, and the build self-test checks for it.
* **Qt / PySide6 (LGPL-3.0).** Qt is linked dynamically. In the installer build, the Qt DLLs are
  ordinary files in the `_internal` folder and can be replaced. The application source
  (MIT) and the build scripts are public, so the portable EXE can be rebuilt against any
  compatible Qt version.
* **FFmpeg (LGPL).** The LGPL build is used, not the GPL build. Its source code is available
  from the FFmpeg project, and the exact build configuration from BtbN/FFmpeg-Builds.
* **Installer.** The setup program is built with Inno Setup (https://jrsoftware.org/isinfo.php),
  whose license permits distributing installers made with it.

## Content

This software contains no content. Users are responsible for only downloading media they
have the right to download. The app does not include any mechanism to bypass DRM, paywalls,
sign-in requirements or other access controls.
