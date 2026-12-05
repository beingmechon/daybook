"""Runtime paths and settings.

Everything lives under one data directory so the whole diary is a single
folder you can back up, sync, or move between machines.
"""

from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "daybook"
LEGACY_DIR = Path.home() / ".daybook"


def data_dir() -> Path:
    """Directory holding the diary, the vault and the API token.

    Order: $DAYBOOK_HOME, then ~/.daybook if it already exists (every install
    before 0.2.0 used it), then the OS data folder: ~/Library/Application
    Support/daybook on macOS, %LOCALAPPDATA%\\daybook on Windows, and
    $XDG_DATA_HOME/daybook (default ~/.local/share/daybook) on Linux.
    """
    override = os.environ.get("DAYBOOK_HOME")
    if override:
        path = Path(override).expanduser()
    elif LEGACY_DIR.exists():
        path = LEGACY_DIR
    else:
        from platformdirs import user_data_path

        path = user_data_path(APP_NAME, appauthor=False)
    path.mkdir(parents=True, exist_ok=True)
    return path


def db_path() -> Path:
    override = os.environ.get("DAYBOOK_DB")
    if override:
        return Path(override).expanduser()
    return data_dir() / "daybook.db"


def token_path() -> Path:
    return data_dir() / "api-token"


def api_token(create: bool = True) -> str | None:
    """The bearer token for the local API and the /mcp endpoint.

    Created on first use with permissions 0600, so other users on the same
    machine cannot read it. $DAYBOOK_TOKEN overrides the file.
    """
    override = os.environ.get("DAYBOOK_TOKEN")
    if override:
        return override
    path = token_path()
    if path.exists():
        return path.read_text().strip() or None
    if not create:
        return None
    import secrets

    token = secrets.token_urlsafe(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(token)
    return token


def web_dir() -> Path:
    return Path(__file__).parent / "web"


DEFAULT_HOST = os.environ.get("DAYBOOK_HOST", "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("DAYBOOK_PORT", "8420"))

#: Global shortcut that opens the quick-log window. Override with
#: DAYBOOK_SHORTCUT, e.g. "ctrl+alt+space".
QUICK_SHORTCUT = os.environ.get("DAYBOOK_SHORTCUT", "cmd+shift+d")
