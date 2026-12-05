"""Remember the diary's master key in the OS credential store, on any OS.

This is the cross-platform counterpart of :mod:`daybook.keychain` (Touch ID,
macOS only). It uses the ``keyring`` library:

- macOS: the login Keychain
- Windows: Credential Locker
- Linux: Secret Service (GNOME Keyring, KWallet 6) or KWallet

It is opt-in (``day keyring``). With it on, background processes that run as
you, such as ``day mcp`` started by an AI client or the end-of-day job, can
unlock the diary without a password prompt. That is the trade: anything that
runs as you while you are logged in can read the key, the same as the
convenience tier of Touch ID. The encrypted file on disk stays protected when
the machine is off, locked or stolen.
"""

from __future__ import annotations

import base64

from . import config

SERVICE = "daybook"


class Unavailable(RuntimeError):
    """Raised when no usable credential store exists on this machine."""


def _account() -> str:
    # One entry per diary folder, so a test or second diary never collides.
    return f"master-key:{config.data_dir().resolve()}"


def _keyring():
    import keyring
    from keyring.backends import fail

    backend = keyring.get_keyring()
    name = type(backend).__module__ + "." + type(backend).__name__
    if isinstance(backend, fail.Keyring) or "null" in name.lower():
        raise Unavailable(
            "no credential store found. On Linux, install and unlock GNOME "
            "Keyring or KWallet; on a headless machine, use the password."
        )
    return keyring


def available() -> tuple[bool, str]:
    """Return (usable, reason)."""
    try:
        _keyring()
    except Unavailable as exc:
        return False, str(exc)
    except Exception as exc:  # noqa: BLE001 - a broken backend is "unavailable"
        return False, f"credential store error: {exc}"
    return True, ""


def store(master_key: bytes) -> None:
    _keyring().set_password(SERVICE, _account(), base64.b64encode(master_key).decode())


def retrieve() -> bytes | None:
    """Return the stored key, or None when nothing is stored or no store exists."""
    try:
        value = _keyring().get_password(SERVICE, _account())
    except Unavailable:
        return None
    return base64.b64decode(value) if value else None


def is_enrolled() -> bool:
    try:
        return retrieve() is not None
    except Exception:  # noqa: BLE001
        return False


def forget() -> None:
    try:
        _keyring().delete_password(SERVICE, _account())
    except Exception:  # noqa: BLE001 - nothing stored, or no store: both mean "gone"
        pass
