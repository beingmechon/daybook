"""Key management for the encrypted diary.

Design
------
One random 32-byte *master key* encrypts the database. The master key is never
stored in the clear. Instead it is wrapped (encrypted) once per unlock method,
and any single wrapper can recover it:

    password       -> scrypt(password, salt) -> AES-GCM unwrap -> master key
    recovery key   -> scrypt(recovery, salt) -> AES-GCM unwrap -> master key
    Touch ID       -> macOS Keychain, biometry-gated             -> master key

Wrappers live in ``vault.json`` next to the database. Losing every wrapper
means losing the diary, which is why setup insists on showing the recovery key.

Changing the password rewraps the master key; it never re-encrypts the
database, so it is instant and cannot corrupt anything.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MASTER_KEY_BYTES = 32
SALT_BYTES = 16
NONCE_BYTES = 12
VAULT_VERSION = 1

# scrypt cost. n=2**17 with r=8 costs roughly 128 MB and a few hundred ms on an
# M-series Mac, which is the right order for an interactive unlock.
SCRYPT_N = 1 << 17
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_MAXMEM = 256 * 1024 * 1024

# Crockford-style alphabet: no I, L, O, U, so a handwritten recovery key
# survives being read back off paper.
_RECOVERY_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
RECOVERY_GROUPS = 6
RECOVERY_GROUP_LEN = 5


class CryptoError(Exception):
    """Base class for unlock and vault failures."""


class BadPassword(CryptoError):
    """The supplied password or recovery key did not unwrap the master key."""


class VaultCorrupt(CryptoError):
    """The vault file is unreadable or internally inconsistent."""


# --------------------------------------------------------------------------- #
# primitives
# --------------------------------------------------------------------------- #


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _unb64(text: str) -> bytes:
    try:
        return base64.b64decode(text.encode("ascii"), validate=True)
    except Exception as exc:  # noqa: BLE001 - any decode failure is corruption
        raise VaultCorrupt("vault contains malformed base64") from exc


def normalise_secret(secret: str) -> bytes:
    """Normalise a human-typed secret before it reaches the KDF.

    NFKC keeps accented characters stable across input methods, so a password
    typed on one keyboard layout still unlocks on another.
    """
    return unicodedata.normalize("NFKC", secret).encode("utf-8")


def derive_key(secret: str, salt: bytes) -> bytes:
    """Stretch a password or recovery key into a 32-byte wrapping key."""
    return hashlib.scrypt(
        normalise_secret(secret),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        maxmem=SCRYPT_MAXMEM,
        dklen=32,
    )


def new_master_key() -> bytes:
    return secrets.token_bytes(MASTER_KEY_BYTES)


def encrypt(key: bytes, plaintext: bytes, associated: bytes = b"") -> bytes:
    """AES-256-GCM. The nonce is prepended to the ciphertext."""
    nonce = secrets.token_bytes(NONCE_BYTES)
    return nonce + AESGCM(key).encrypt(nonce, plaintext, associated)


def decrypt(key: bytes, blob: bytes, associated: bytes = b"") -> bytes:
    if len(blob) <= NONCE_BYTES:
        raise VaultCorrupt("ciphertext is too short to contain a nonce")
    nonce, body = blob[:NONCE_BYTES], blob[NONCE_BYTES:]
    try:
        return AESGCM(key).decrypt(nonce, body, associated)
    except InvalidTag as exc:
        raise BadPassword("wrong key, or the data has been tampered with") from exc


# --------------------------------------------------------------------------- #
# recovery keys
# --------------------------------------------------------------------------- #


def new_recovery_key() -> str:
    """A 30-character recovery key, grouped for legibility.

    Thirty characters over a 32-symbol alphabet is 150 bits of entropy, so the
    recovery key is strong enough to be the only wrapper standing.
    """
    chars = [secrets.choice(_RECOVERY_ALPHABET) for _ in range(RECOVERY_GROUPS * RECOVERY_GROUP_LEN)]
    groups = [
        "".join(chars[i : i + RECOVERY_GROUP_LEN])
        for i in range(0, len(chars), RECOVERY_GROUP_LEN)
    ]
    return "-".join(groups)


def canonical_recovery_key(text: str) -> str:
    """Accept a recovery key however it was retyped.

    Case, spaces and dashes are all discarded, and the digits/letters people
    reliably confuse are folded onto the alphabet's members.
    """
    cleaned = "".join(ch for ch in text.upper() if ch.isalnum())
    folded = cleaned.translate(str.maketrans({"I": "1", "L": "1", "O": "0", "U": "V"}))
    return folded


# --------------------------------------------------------------------------- #
# vault file
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Wrapper:
    """One way of recovering the master key."""

    kind: str  # "password" | "recovery"
    salt: bytes
    blob: bytes

    def to_json(self) -> dict[str, str]:
        return {"kind": self.kind, "salt": _b64(self.salt), "blob": _b64(self.blob)}

    @staticmethod
    def from_json(data: dict[str, Any]) -> Wrapper:
        try:
            return Wrapper(str(data["kind"]), _unb64(data["salt"]), _unb64(data["blob"]))
        except KeyError as exc:
            raise VaultCorrupt(f"wrapper is missing {exc}") from exc

    @staticmethod
    def wrap(kind: str, secret: str, master_key: bytes) -> Wrapper:
        salt = secrets.token_bytes(SALT_BYTES)
        key = derive_key(secret, salt)
        # The kind is authenticated, so a password wrapper cannot be silently
        # relabelled as a recovery wrapper in the JSON.
        return Wrapper(kind, salt, encrypt(key, master_key, associated=kind.encode()))

    def unwrap(self, secret: str) -> bytes:
        key = derive_key(secret, self.salt)
        master = decrypt(key, self.blob, associated=self.kind.encode())
        if len(master) != MASTER_KEY_BYTES:
            raise VaultCorrupt("unwrapped master key has the wrong length")
        return master


class Vault:
    """The ``vault.json`` file: wrappers plus a check value for the master key."""

    def __init__(self, path: Path, data: dict[str, Any]):
        self.path = path
        self._data = data

    # -- lifecycle ---------------------------------------------------------- #

    @staticmethod
    def exists(path: Path) -> bool:
        return path.is_file()

    @staticmethod
    def create(path: Path, password: str) -> tuple[Vault, bytes, str]:
        """Set up a new vault. Returns the vault, master key and recovery key."""
        if not password:
            raise CryptoError("a password is required")
        master_key = new_master_key()
        recovery = new_recovery_key()
        data = {
            "version": VAULT_VERSION,
            "check": _b64(master_check(master_key)),
            "wrappers": [
                Wrapper.wrap("password", password, master_key).to_json(),
                Wrapper.wrap("recovery", canonical_recovery_key(recovery), master_key).to_json(),
            ],
        }
        vault = Vault(path, data)
        vault.save()
        return vault, master_key, recovery

    @staticmethod
    def load(path: Path) -> Vault:
        try:
            data = json.loads(path.read_text())
        except FileNotFoundError as exc:
            raise VaultCorrupt(f"no vault at {path}") from exc
        except json.JSONDecodeError as exc:
            raise VaultCorrupt("vault.json is not valid JSON") from exc
        if data.get("version") != VAULT_VERSION:
            raise VaultCorrupt(f"unsupported vault version: {data.get('version')}")
        if not data.get("wrappers"):
            raise VaultCorrupt("vault has no unlock methods left")
        return Vault(path, data)

    def save(self) -> None:
        """Write atomically, so an interrupted save cannot destroy the vault."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._data, indent=2))
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    # -- unlocking ---------------------------------------------------------- #

    @property
    def wrappers(self) -> list[Wrapper]:
        return [Wrapper.from_json(w) for w in self._data["wrappers"]]

    def kinds(self) -> list[str]:
        return [w.kind for w in self.wrappers]

    def unlock(self, secret: str, *, kind: str | None = None) -> bytes:
        """Try the secret against matching wrappers and return the master key."""
        candidates = [w for w in self.wrappers if kind is None or w.kind == kind]
        if not candidates:
            raise BadPassword(f"no {kind} set up for this diary")
        for wrapper in candidates:
            try:
                master = wrapper.unwrap(secret)
            except BadPassword:
                continue
            self.verify(master)
            return master
        raise BadPassword("that does not unlock this diary")

    def unlock_with_recovery(self, recovery: str) -> bytes:
        return self.unlock(canonical_recovery_key(recovery), kind="recovery")

    def verify(self, master_key: bytes) -> None:
        """Confirm a master key matches this vault, whatever route supplied it.

        Touch ID hands back a key from the Keychain rather than unwrapping one,
        so this is what catches a stale Keychain entry left over from a diary
        that has since been reset.
        """
        expected = _unb64(self._data["check"])
        if not hmac.compare_digest(expected, master_check(master_key)):
            raise BadPassword("this key does not belong to this diary")

    # -- changing secrets --------------------------------------------------- #

    def set_password(self, master_key: bytes, new_password: str) -> None:
        """Replace the password wrapper. The database is untouched."""
        if not new_password:
            raise CryptoError("a password is required")
        self.verify(master_key)
        others = [w for w in self.wrappers if w.kind != "password"]
        self._data["wrappers"] = [
            Wrapper.wrap("password", new_password, master_key).to_json(),
            *[w.to_json() for w in others],
        ]
        self.save()

    def reset_recovery_key(self, master_key: bytes) -> str:
        """Issue a fresh recovery key, invalidating the old one."""
        self.verify(master_key)
        recovery = new_recovery_key()
        others = [w for w in self.wrappers if w.kind != "recovery"]
        self._data["wrappers"] = [
            *[w.to_json() for w in others],
            Wrapper.wrap("recovery", canonical_recovery_key(recovery), master_key).to_json(),
        ]
        self.save()
        return recovery


def master_check(master_key: bytes) -> bytes:
    """A value derived from the master key that reveals nothing about it."""
    return hashlib.blake2b(master_key, digest_size=32, person=b"daybook-check").digest()
