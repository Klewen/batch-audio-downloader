from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

# Qt tests run without a visible window unless explicitly overridden.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]

# Links to Creative Commons (CC BY) licensed videos used by the network tests.
CC_VIDEOS = {
    "JOhiWY7XmoY": "Caminandes 1: Llama Drama (Pablo Vazquez, CC BY)",
    "SkVqJ1SGeL0": "Caminandes 3: Llamigos (Blender, CC BY)",
}


def pytest_addoption(parser):
    parser.addoption("--run-network", action="store_true", help="run tests that download from YouTube")


def pytest_collection_modifyitems(config, items):
    if config.getoption("--run-network"):
        return
    skip = pytest.mark.skip(reason="needs --run-network")
    for item in items:
        if "network" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Every test gets its own data directory."""
    home = tmp_path / "home"
    monkeypatch.setenv("BATCH_AUDIO_DOWNLOADER_HOME", str(home))
    return home


def _find_tool(name: str) -> str | None:
    for candidate in (ROOT / "build" / "tools" / "ffmpeg" / f"{name}.exe",):
        if candidate.is_file():
            return str(candidate)
    return shutil.which(name)


@pytest.fixture(scope="session")
def ffmpeg_tools():
    ffmpeg, ffprobe = _find_tool("ffmpeg"), _find_tool("ffprobe")
    if not (ffmpeg and ffprobe):
        pytest.skip("FFmpeg is not available (run the build script or install FFmpeg)")
    return ffmpeg, ffprobe


@pytest.fixture(scope="session")
def deno_path():
    candidate = ROOT / "build" / "tools" / "deno" / "deno.exe"
    if candidate.is_file():
        return str(candidate)
    found = shutil.which("deno")
    if not found:
        pytest.skip("Deno is not available")
    return found


@pytest.fixture
def make_mp3(ffmpeg_tools, tmp_path):
    ffmpeg, _ = ffmpeg_tools

    def make(name: str = "tone.mp3", seconds: float = 3.0, comment: str | None = None) -> Path:
        out = tmp_path / name
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
               f"sine=frequency=440:duration={seconds}", "-c:a", "libmp3lame", "-b:a", "128k"]
        if comment:
            cmd += ["-metadata", f"comment={comment}"]
        subprocess.run([*cmd, str(out)], check=True)
        return out

    return make
