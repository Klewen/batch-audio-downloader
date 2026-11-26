# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec producing two builds from one analysis:

* dist/BatchAudioDownloader-Portable.exe   single-file portable executable
* dist/BatchAudioDownloader/               folder build used by the Windows installer

Build with:  python -m PyInstaller --noconfirm packaging/BatchAudioDownloader.spec
"""

import sys
from pathlib import Path

from PyInstaller.utils.hooks import copy_metadata
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

ROOT = Path(SPECPATH).resolve().parent  # noqa: F821 - provided by PyInstaller
sys.path.insert(0, str(ROOT / "src"))
from batch_audio_downloader import APP_NAME, __version__  # noqa: E402

RESOURCES = ROOT / "src" / "batch_audio_downloader" / "resources"
ICON = str(RESOURCES / "icon.ico")
WORK = Path(workpath)  # noqa: F821 - provided by PyInstaller
WORK.mkdir(parents=True, exist_ok=True)

numbers = tuple(int(part) for part in __version__.split(".")[:3]) + (0,)
version_file = WORK / "version_info.txt"
version_file.write_text(
    str(
        VSVersionInfo(
            ffi=FixedFileInfo(filevers=numbers, prodvers=numbers, mask=0x3F, flags=0x0, OS=0x40004,
                              fileType=0x1, subtype=0x0, date=(0, 0)),
            kids=[
                StringFileInfo([
                    StringTable("040904B0", [
                        StringStruct("CompanyName", "Batch Audio Downloader contributors"),
                        StringStruct("FileDescription", APP_NAME),
                        StringStruct("FileVersion", __version__),
                        StringStruct("InternalName", "BatchAudioDownloader"),
                        StringStruct("LegalCopyright", "MIT License"),
                        StringStruct("OriginalFilename", "BatchAudioDownloader.exe"),
                        StringStruct("ProductName", APP_NAME),
                        StringStruct("ProductVersion", __version__),
                    ])
                ]),
                VarFileInfo([VarStruct("Translation", [1033, 1200])]),
            ],
        )
    ),
    encoding="utf-8",
)

datas = [
    (str(RESOURCES), "batch_audio_downloader/resources"),
    (str(ROOT / "THIRD_PARTY_NOTICES.md"), "batch_audio_downloader/resources"),
    (str(ROOT / "LICENSE"), "batch_audio_downloader/resources"),
]
datas += copy_metadata("yt-dlp")

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=datas,
    hiddenimports=["PySide6.QtSvg"],
    hookspath=[],
    runtime_hooks=[],
    # mutagen is GPL licensed and not needed: MP3 tags and cover art are written with FFmpeg.
    excludes=["mutagen", "tkinter", "_tkinter", "curl_cffi", "secretstorage"],
    noarchive=False,
    optimize=0,
)

# Drop large Qt parts the app never uses (software OpenGL renderer, translations, QML).
_DROP = ("opengl32sw.dll", "qt6pdf", "qt6qml", "qt6quick", "qt6virtualkeyboard")
a.binaries = [b for b in a.binaries if not any(part in b[0].lower() for part in _DROP)]
a.datas = [d for d in a.datas if "/translations/" not in d[0].replace("\\", "/").lower()
           and "\\translations\\" not in d[0].lower()]

pyz = PYZ(a.pure)

portable = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="BatchAudioDownloader-Portable",
    icon=ICON,
    version=str(version_file),
    console=False,
    disable_windowed_traceback=False,
    upx=False,
    runtime_tmpdir=None,
)

folder_exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="BatchAudioDownloader",
    icon=ICON,
    version=str(version_file),
    console=False,
    upx=False,
)

COLLECT(
    folder_exe,
    a.binaries,
    a.datas,
    name="BatchAudioDownloader",
    upx=False,
)
