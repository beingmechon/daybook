"""The encrypted database file.

While the diary is unlocked it lives in an in-memory SQLite database, which
means FTS5 search, triggers and foreign keys all behave exactly as they do in
the plaintext build. On disk it is a single AES-256-GCM blob and nothing else:
no temporary decrypted copy is ever written, not even during a flush.

That trade is deliberate for a personal diary, where the whole database is
measured in megabytes. It does mean one writer at a time, so a lock file keeps
the desktop app and the CLI from clobbering each other.
"""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import threading
from pathlib import Path

from . import crypto

MAGIC = b"DYBK\x01"

#: Paths open in *this* process. The PID lock catches a second Daybook
#: process, but two instances inside one process share a PID and would both
#: pass that check, then silently overwrite each other on flush.
_OPEN_IN_PROCESS: set[Path] = set()


class Locked(RuntimeError):
    """Another Daybook process holds the write lock."""


class LockFile:
    """A PID lock beside the database.

    A lock whose PID is gone is treated as stale and taken over, so a crash
    does not leave the diary permanently unopenable.
    """

    def __init__(self, path: Path):
        self.path = path
        self._held = False

    def acquire(self) -> None:
        resolved = self.path.resolve()
        if resolved in _OPEN_IN_PROCESS:
            raise Locked("this diary is already open in this process")
        if self.path.exists():
            owner = self._owner()
            if owner is not None and owner != os.getpid() and _pid_alive(owner):
                raise Locked(
                    f"another Daybook process (pid {owner}) has the diary open. "
                    "Close it, then try again."
                )
            self.path.unlink(missing_ok=True)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(str(os.getpid()))
        _OPEN_IN_PROCESS.add(resolved)
        self._held = True

    def release(self) -> None:
        if self._held:
            _OPEN_IN_PROCESS.discard(self.path.resolve())
            if self._owner() == os.getpid():
                self.path.unlink(missing_ok=True)
        self._held = False

    def _owner(self) -> int | None:
        try:
            return int(self.path.read_text().strip())
        except (OSError, ValueError):
            return None


def _pid_alive(pid: int) -> bool:
    """Say whether a process exists, without touching it.

    On Windows, ``os.kill(pid, 0)`` calls TerminateProcess, so it would kill
    the process that holds the lock. Ask the kernel through OpenProcess there.
    """
    if pid <= 0:
        return False
    if sys.platform == "win32":
        return _pid_alive_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, owned by someone else
    return True


def _pid_alive_windows(pid: int) -> bool:
    import ctypes
    from ctypes import wintypes

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    ERROR_ACCESS_DENIED = 5
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        # Access denied means the process exists but belongs to someone else.
        return ctypes.get_last_error() == ERROR_ACCESS_DENIED
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


class EncryptedDatabase:
    """An unlocked diary: an in-memory connection plus its encrypted file."""

    def __init__(self, path: Path, master_key: bytes):
        self.path = path
        self._key = master_key
        self._lock = LockFile(path.with_suffix(path.suffix + ".lock"))
        self._conn: sqlite3.Connection | None = None
        #: Serialises every use of the shared in-memory connection. The API runs
        #: sync routes on a thread pool, so parallel requests reach it at once.
        self.mutex = threading.RLock()
        #: ``total_changes`` at the last write to disk; -1 forces the next flush.
        self._flushed_changes = -1

    # -- lifecycle ---------------------------------------------------------- #

    def open(self) -> sqlite3.Connection:
        from . import db  # imported here to avoid a circular import at module load

        self._lock.acquire()
        try:
            conn = sqlite3.connect(":memory:", check_same_thread=False)
            conn.row_factory = sqlite3.Row
            if self.path.exists() and self.path.stat().st_size > len(MAGIC):
                conn.deserialize(self._read())
            conn.execute("PRAGMA foreign_keys = ON")
            # The schema call is idempotent and seeds tenants on a fresh diary.
            conn.executescript(db.SCHEMA)
            conn.execute(f"PRAGMA user_version = {db.SCHEMA_VERSION}")
            if not conn.execute("SELECT 1 FROM tenants LIMIT 1").fetchone():
                db.seed_tenants(conn)
            conn.commit()
            self._conn = conn
            self.flush(force=True)
            return conn
        except Exception:
            self._lock.release()
            raise

    @property
    def connection(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("the diary is not unlocked")
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            try:
                self.flush()
            finally:
                self._conn.close()
                self._conn = None
        self._lock.release()

    # -- disk --------------------------------------------------------------- #

    def _read(self) -> bytes:
        raw = self.path.read_bytes()
        if not raw.startswith(MAGIC):
            raise crypto.VaultCorrupt(
                f"{self.path.name} is not a Daybook encrypted database"
            )
        return crypto.decrypt(self._key, raw[len(MAGIC):], associated=MAGIC)

    def flush(self, force: bool = False) -> None:
        """Encrypt the current state and replace the file atomically.

        Skips the write when no row changed since the last flush, unless
        ``force`` is set. Reads therefore do not re-encrypt the diary.
        """
        with self.mutex:
            if self._conn is None:
                return
            changes = self._conn.total_changes
            if not force and changes == self._flushed_changes:
                return
            blob = self._conn.serialize()
            payload = MAGIC + crypto.encrypt(self._key, blob, associated=MAGIC)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # Write, fsync, then rename: the diary is either the old file or the
            # new one, never a half-written blob. A unique temp name means two
            # writers can never rename or chmod each other's file.
            fd, tmp_name = tempfile.mkstemp(
                dir=self.path.parent, prefix=self.path.name + ".", suffix=".tmp"
            )
            tmp = Path(tmp_name)
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.chmod(tmp, 0o600)
                os.replace(tmp, self.path)
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise
            self._flushed_changes = changes

    def rekey(self, master_key: bytes) -> None:
        """Re-encrypt under a new master key."""
        self._key = master_key
        self.flush(force=True)

    # -- import / export ----------------------------------------------------- #

    def import_plaintext(self, source: Path) -> int:
        """Copy every entry out of an unencrypted diary into this one.

        Returns the number of entries imported. Tenants are matched by slug and
        created when missing, so a plaintext diary with custom tenants survives
        the move intact.
        """
        from . import store

        if not source.exists():
            return 0
        plain = sqlite3.connect(source)
        plain.row_factory = sqlite3.Row
        try:
            tables = {
                r["name"] for r in plain.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if "entries" not in tables or "tenants" not in tables:
                return 0

            conn = self.connection
            existing = {t["slug"] for t in store.list_tenants(conn, include_archived=True)}
            for row in plain.execute("SELECT * FROM tenants"):
                if row["slug"] not in existing:
                    import json as _json
                    store.create_tenant(
                        conn,
                        slug=row["slug"],
                        name=row["name"],
                        color=row["color"],
                        prompt=row["prompt"],
                        fields=_json.loads(row["field_schema"]),
                    )

            imported = 0
            rows = plain.execute(
                """SELECT e.*, t.slug AS tenant_slug FROM entries e
                   JOIN tenants t ON t.id = e.tenant_id ORDER BY e.id"""
            )
            for row in rows:
                import json as _json
                store.add_entry(
                    conn,
                    tenant=row["tenant_slug"],
                    body=row["body"] or row["title"],
                    title=row["title"],
                    day=row["day"],
                    at=row["at"],
                    minutes=row["minutes"],
                    meta=_json.loads(row["meta"]),
                )
                imported += 1
            conn.commit()
            self.flush()
            return imported
        finally:
            plain.close()
