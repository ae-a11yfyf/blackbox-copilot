"""Filesystem locations that work both from the source tree and inside a
PyInstaller executable.

- resources (app.py, core/, ui/, .streamlit/config.toml): the project folder in
  development, `sys._MEIPASS` (temporary extraction folder) once packaged;
- user data (data/batteries.json, logs): the project's `data/` folder in
  development, a `data/` folder next to `BlackboxCoPilot.exe` once packaged, so it
  survives between launches. `BLACKBOX_COPILOT_DATA_DIR` overrides both.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

DATA_DIR_ENV = "BLACKBOX_COPILOT_DATA_DIR"
PROJECT_ROOT = Path(__file__).resolve().parents[1]


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_dir() -> Path:
    """Folder that contains app.py and the bundled resources."""
    return Path(getattr(sys, "_MEIPASS", PROJECT_ROOT))


def user_data_dir() -> Path:
    """Writable folder for persistent user data."""
    override = os.environ.get(DATA_DIR_ENV)
    if override:
        return Path(override)
    if is_frozen():
        return Path(sys.executable).resolve().parent / "data"
    return PROJECT_ROOT / "data"
