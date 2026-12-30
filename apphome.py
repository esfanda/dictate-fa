"""Where the program's own files live.

Running from source, that is the folder of the .py files. Frozen by PyInstaller, it is the
folder of the .exe, where the installer puts node.exe, the engine, the fonts and the models.
"""
from __future__ import annotations

import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
HOME = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
