"""Entry point for Daybook.app.

Diagnostics: create the file ``~/.daybook-selftest`` and launch the app. It
writes a report to ``/tmp/daybook-selftest.txt``, removes the marker and
exits without opening a window. A marker file rather than an environment
variable, because launching through LaunchServices (``open Daybook.app``)
does not carry the shell's environment, and that is the launch path that
actually matters for entitlements.
"""

from __future__ import annotations

import pathlib
import sys
import traceback

MARKER = pathlib.Path.home() / ".daybook-selftest"
REPORT = pathlib.Path("/tmp/daybook-selftest.txt")
PROBE_ACCOUNT = "selftest-probe"


def _keychain_strategies(lines: list[str]) -> None:
    """Try each way of storing a key and record which the OS actually allows.

    Written as a probe rather than an assumption: whether a given strategy
    works depends on how the bundle was signed, which is not knowable from
    the source alone.
    """
    import Security

    from daybook import keychain

    def cleanup(extra: dict | None = None) -> None:
        Security.SecItemDelete({
            Security.kSecClass: Security.kSecClassGenericPassword,
            Security.kSecAttrService: keychain.SERVICE,
            Security.kSecAttrAccount: PROBE_ACCOUNT,
            **(extra or {}),
        })

    base = {
        Security.kSecClass: Security.kSecClassGenericPassword,
        Security.kSecAttrService: keychain.SERVICE,
        Security.kSecAttrAccount: PROBE_ACCOUNT,
        Security.kSecValueData: b"probe",
    }

    control, _ = Security.SecAccessControlCreateWithFlags(
        None,
        Security.kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
        Security.kSecAccessControlBiometryCurrentSet,
        None,
    )

    attempts = {
        "A biometry + default keychain": {**base, Security.kSecAttrAccessControl: control},
        "B biometry + legacy keychain": {
            **base,
            Security.kSecAttrAccessControl: control,
            Security.kSecUseDataProtectionKeychain: False,
        },
        "C biometry + data protection": {
            **base,
            Security.kSecAttrAccessControl: control,
            Security.kSecUseDataProtectionKeychain: True,
        },
        "D plain, no access control": base,
    }

    for label, query in attempts.items():
        cleanup()
        try:
            status = Security.SecItemAdd(query, None)
            code = status[0] if isinstance(status, tuple) else status
        except Exception as exc:  # noqa: BLE001
            lines.append(f"  {label:<32} EXCEPTION {exc}")
            continue
        verdict = "OK" if code == 0 else ("missing entitlement" if code == -34018 else "")
        lines.append(f"  {label:<32} status={code} {verdict}")
        cleanup()


def selftest() -> int:
    lines: list[str] = []

    def note(label: str, value: object) -> None:
        lines.append(f"{label:<18} {value}")

    code = 0
    try:
        from daybook import config, keychain, unlock

        note("executable", sys.executable)
        note("frozen", getattr(sys, "frozen", False))
        note("data dir", config.data_dir())
        note("lock screen", (config.web_dir() / "lock.html").exists())

        available = keychain.availability()
        note("biometrics on Mac", available.usable or available.reason)
        note("touch id set up", keychain.is_enrolled())

        status = unlock.status()
        note("diary configured", status.configured)
        note("plaintext rows", status.plaintext_entries)

        lines.append("")
        lines.append("keychain strategies:")
        _keychain_strategies(lines)
    except Exception:
        lines.append(traceback.format_exc())
        code = 2

    REPORT.write_text("\n".join(lines) + "\n")
    MARKER.unlink(missing_ok=True)
    return code


def main() -> int:
    if MARKER.exists():
        return selftest()
    from daybook.desktop import main as run_app

    run_app()
    return 0


if __name__ == "__main__":
    sys.exit(main())
