"""Unlocking the diary: the one place that turns a secret into an open database.

The desktop app, the CLI and the tests all come through here, so there is a
single answer to "what counts as unlocked".
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import config, crypto, db, keychain, keystore, secure


def vault_path() -> Path:
    return config.data_dir() / "vault.json"


def secure_db_path() -> Path:
    return config.data_dir() / "daybook.dbx"


def plaintext_db_path() -> Path:
    return config.db_path()


@dataclass(frozen=True)
class Status:
    """What the lock screen needs to know before it draws itself."""

    configured: bool
    touch_id_available: bool
    touch_id_enrolled: bool
    touch_id_reason: str
    #: "enforced" or "convenience"; see daybook.keychain for what differs.
    touch_id_tier: str
    plaintext_entries: int

    def as_dict(self) -> dict[str, object]:
        return {
            "configured": self.configured,
            "touchIdAvailable": self.touch_id_available,
            "touchIdEnrolled": self.touch_id_enrolled,
            "touchIdReason": self.touch_id_reason,
            "touchIdTier": self.touch_id_tier,
            "plaintextEntries": self.plaintext_entries,
        }


def status() -> Status:
    available = keychain.availability()
    return Status(
        configured=crypto.Vault.exists(vault_path()),
        touch_id_available=available.usable,
        touch_id_enrolled=available.usable and keychain.is_enrolled(),
        touch_id_reason=available.reason,
        touch_id_tier=keychain.current_tier() or available.tier,
        plaintext_entries=count_plaintext_entries(),
    )


def count_plaintext_entries() -> int:
    """How many entries sit in an old unencrypted diary, if one exists."""
    path = plaintext_db_path()
    if not path.exists():
        return 0
    import sqlite3

    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error:
        return 0


class Session:
    """An unlocked diary. Closing it re-encrypts and releases the lock."""

    def __init__(self, vault: crypto.Vault, database: secure.EncryptedDatabase, master_key: bytes):
        self.vault = vault
        self.database = database
        self._master_key = master_key
        db.use_encrypted(database)

    @property
    def master_key(self) -> bytes:
        return self._master_key

    def close(self) -> None:
        db.use_encrypted(None)
        self.database.close()

    # -- secrets ------------------------------------------------------------ #

    def change_password(self, new_password: str) -> None:
        self.vault.set_password(self._master_key, new_password)

    def reset_recovery_key(self) -> str:
        return self.vault.reset_recovery_key(self._master_key)

    def enable_touch_id(self) -> str:
        """Store the key for Touch ID. Returns the protection tier achieved."""
        return keychain.store(self._master_key)

    def disable_touch_id(self) -> None:
        keychain.forget()

    def enable_keyring(self) -> None:
        """Store the key in the OS credential store (any OS)."""
        keystore.store(self._master_key)

    def disable_keyring(self) -> None:
        keystore.forget()

    # -- migration ----------------------------------------------------------- #

    def import_plaintext(self) -> int:
        return self.database.import_plaintext(plaintext_db_path())


def _open(vault: crypto.Vault, master_key: bytes) -> Session:
    database = secure.EncryptedDatabase(secure_db_path(), master_key)
    database.open()
    return Session(vault, database, master_key)


def create(password: str) -> tuple[Session, str]:
    """Set up a brand new encrypted diary. Returns the session and recovery key."""
    path = vault_path()
    if crypto.Vault.exists(path):
        raise crypto.CryptoError("this diary already has a password")
    vault, master_key, recovery = crypto.Vault.create(path, password)
    return _open(vault, master_key), recovery


def with_password(password: str) -> Session:
    vault = crypto.Vault.load(vault_path())
    return _open(vault, vault.unlock(password, kind="password"))


def with_recovery_key(recovery: str) -> Session:
    vault = crypto.Vault.load(vault_path())
    return _open(vault, vault.unlock_with_recovery(recovery))


def with_touch_id(prompt: str = keychain.PROMPT) -> Session:
    """Unlock with a fingerprint.

    A key that no longer matches the vault means the diary was reset while a
    stale Keychain entry survived; drop it and make the user type the password.
    """
    vault = crypto.Vault.load(vault_path())
    master_key = keychain.retrieve(prompt)
    try:
        vault.verify(master_key)
    except crypto.BadPassword:
        keychain.forget()
        raise
    return _open(vault, master_key)


def with_keyring() -> Session:
    """Unlock silently with the key stored by ``day keyring``.

    Raises LookupError when no key is stored. A stale key (the diary was
    reset) is dropped, and BadPassword is raised.
    """
    vault = crypto.Vault.load(vault_path())
    master_key = keystore.retrieve()
    if master_key is None:
        raise LookupError("no key stored in the OS credential store")
    try:
        vault.verify(master_key)
    except crypto.BadPassword:
        keystore.forget()
        raise
    return _open(vault, master_key)


def is_encrypted_diary() -> bool:
    return crypto.Vault.exists(vault_path())


def unattended() -> Session | None:
    """Unlock without a terminal: the OS keyring first, then Touch ID.

    Returns None when neither is set up, or when Touch ID was cancelled.
    Background processes (``day mcp``, scheduled jobs) use this. They never
    ask for the password.
    """
    if keystore.is_enrolled():
        try:
            return with_keyring()
        except (LookupError, crypto.BadPassword):
            pass
    if keychain.availability().usable and keychain.is_enrolled():
        try:
            return with_touch_id("let an app read your Daybook")
        except Exception:  # noqa: BLE001 - cancelled, no sensor, stale key
            return None
    return None
