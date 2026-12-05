"""Runtime paths and settings.

Everything lives under one data directory so the whole diary is a single
folder you can back up, sync, or move between machines.
"""

from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "daybook"


def data_dir() -> Path:
    """Directory holding the SQLite database and any exports."""
    override = os.environ.get("DAYBOOK_HOME")
    if override:
        path = Path(override).expanduser()
    else:
        path = Path.home() / ".daybook"
    path.mkdir(parents=True, exist_ok=True)
    return path


def db_path() -> Path:
    override = os.environ.get("DAYBOOK_DB")
    if override:
        return Path(override).expanduser()
    return data_dir() / "daybook.db"


def web_dir() -> Path:
    return Path(__file__).parent / "web"


DEFAULT_HOST = os.environ.get("DAYBOOK_HOST", "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("DAYBOOK_PORT", "8420"))

#: Global shortcut that opens the quick-log window. Override with
#: DAYBOOK_SHORTCUT, e.g. "ctrl+alt+space".
QUICK_SHORTCUT = os.environ.get("DAYBOOK_SHORTCUT", "cmd+shift+d")
