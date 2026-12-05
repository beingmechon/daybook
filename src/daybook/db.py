"""SQLite storage for tenants and entries.

Design notes
------------
Tenants are rows, not an enum. Each one carries its own ``field_schema``, so
Work can require a project and a status while Health requires a kind and a
duration. Per-tenant field values live in ``entries.meta`` as JSON and are
validated against that schema at write time -- see :mod:`daybook.tenants`.

Full-text search uses an FTS5 external-content table kept in sync by triggers,
so search stays correct without the application remembering to reindex.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any

from . import config

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS tenants (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    slug         TEXT    NOT NULL UNIQUE,
    name         TEXT    NOT NULL,
    color        TEXT    NOT NULL,
    position     INTEGER NOT NULL DEFAULT 0,
    field_schema TEXT    NOT NULL DEFAULT '[]',
    prompt       TEXT    NOT NULL DEFAULT '',
    archived     INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS entries (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id   INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    day         TEXT    NOT NULL,          -- YYYY-MM-DD, the diary date
    at          TEXT    NOT NULL,          -- HH:MM, local wall clock
    title       TEXT    NOT NULL,
    body        TEXT    NOT NULL DEFAULT '',
    minutes     INTEGER,
    meta        TEXT    NOT NULL DEFAULT '{}',
    created_at  TEXT    NOT NULL,
    updated_at  TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_entries_tenant_day ON entries(tenant_id, day);
CREATE INDEX IF NOT EXISTS idx_entries_day        ON entries(day);

CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
    title, body, content='entries', content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS entries_ai AFTER INSERT ON entries BEGIN
    INSERT INTO entries_fts(rowid, title, body) VALUES (new.id, new.title, new.body);
END;
CREATE TRIGGER IF NOT EXISTS entries_ad AFTER DELETE ON entries BEGIN
    INSERT INTO entries_fts(entries_fts, rowid, title, body)
    VALUES ('delete', old.id, old.title, old.body);
END;
CREATE TRIGGER IF NOT EXISTS entries_au AFTER UPDATE ON entries BEGIN
    INSERT INTO entries_fts(entries_fts, rowid, title, body)
    VALUES ('delete', old.id, old.title, old.body);
    INSERT INTO entries_fts(rowid, title, body) VALUES (new.id, new.title, new.body);
END;
"""


def connect(path: Path | None = None) -> sqlite3.Connection:
    target = path or config.db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, detect_types=0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


#: Set by :func:`use_encrypted` once the diary is unlocked. While it is set,
#: every session runs against the in-memory database and flushes to ciphertext
#: on commit, so callers never need to know which backend they are on.
_ACTIVE: "object | None" = None


def use_encrypted(database: "object | None") -> None:
    """Route all sessions through an unlocked :class:`~daybook.secure.EncryptedDatabase`."""
    global _ACTIVE
    _ACTIVE = database


def is_encrypted() -> bool:
    return _ACTIVE is not None


@contextmanager
def session(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Open a connection, commit on clean exit, roll back on error.

    With an unlocked encrypted diary this reuses the shared in-memory
    connection and re-encrypts the file after a successful commit, rather than
    opening a file of its own.
    """
    if _ACTIVE is not None and path is None:
        # One shared connection: hold the mutex for the whole session so
        # parallel API requests cannot interleave their statements or flushes.
        with _ACTIVE.mutex:
            conn = _ACTIVE.connection
            try:
                yield conn
                conn.commit()
                _ACTIVE.flush()
            except Exception:
                conn.rollback()
                raise
        return

    conn = connect(path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init(path: Path | None = None, *, seed: bool = True) -> Path:
    """Create the schema if missing and optionally seed starter tenants."""
    if _ACTIVE is not None and path is None:
        return config.db_path()
    target = path or config.db_path()
    with session(target) as conn:
        conn.executescript(SCHEMA)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        if seed and not conn.execute("SELECT 1 FROM tenants LIMIT 1").fetchone():
            seed_tenants(conn)
    return target


def seed_tenants(conn: sqlite3.Connection) -> None:
    from .tenants import STARTER_TENANTS

    now = datetime.now().isoformat(timespec="seconds")
    for position, tenant in enumerate(STARTER_TENANTS):
        conn.execute(
            """INSERT INTO tenants (slug, name, color, position, field_schema, prompt, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                tenant["slug"],
                tenant["name"],
                tenant["color"],
                position,
                json.dumps(tenant["fields"]),
                tenant["prompt"],
                now,
            ),
        )


# --------------------------------------------------------------------------- #
# row helpers
# --------------------------------------------------------------------------- #


def row_to_tenant(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "slug": row["slug"],
        "name": row["name"],
        "color": row["color"],
        "position": row["position"],
        "fields": json.loads(row["field_schema"]),
        "prompt": row["prompt"],
        "archived": bool(row["archived"]),
        "created_at": row["created_at"],
    }


def row_to_entry(row: sqlite3.Row) -> dict[str, Any]:
    entry = {
        "id": row["id"],
        "tenant": row["tenant_slug"] if "tenant_slug" in row.keys() else None,
        "tenant_id": row["tenant_id"],
        "day": row["day"],
        "at": row["at"],
        "title": row["title"],
        "body": row["body"],
        "minutes": row["minutes"],
        "meta": json.loads(row["meta"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    return entry


def today() -> str:
    return date.today().isoformat()


def now_hm() -> str:
    return datetime.now().strftime("%H:%M")
