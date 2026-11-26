"""PyInstaller entry point."""

import sys

from batch_audio_downloader.app import main

if __name__ == "__main__":
    sys.exit(main())
