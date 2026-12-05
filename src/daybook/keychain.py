"""Touch ID unlock, backed by the macOS Keychain.

There are two tiers here, and which one you get depends on how the app is
signed. The difference is real, so the app reports it rather than hiding it.

**enforced** -- the master key lives in the data-protection keychain behind
``kSecAccessControlBiometryCurrentSet``. securityd releases it only after the
biometric check passes; nothing in this process can talk it out of that. This
needs the ``keychain-access-groups`` entitlement, which in turn needs a paid
Apple Developer ID and a provisioning profile.

**convenience** -- the fallback when that entitlement is unavailable. The
fingerprint is still checked for real, by ``LAContext.evaluatePolicy``, but
the key itself sits in the legacy login keychain without an enforced gate, so
code running as you on an unlocked Mac could read it directly and skip the
prompt.

The legacy keychain *accepts* an access control and then ignores it: an item
written that way hands its data back with no authentication at all. That was
measured, not assumed, and it is why the fallback does its own explicit
LocalAuthentication check instead of trusting the flags.

What both tiers share: the encrypted diary on disk is useless without the
master key, and the master key is never written to disk in the clear. A
stolen laptop, a Time Machine backup, or a synced folder gives up nothing.
The convenience tier weakens the fingerprint, never the password.
"""

from __future__ import annotations

import sys
import threading
from dataclasses import dataclass

#: errSecMissingEntitlement, returned when the data-protection keychain
#: refuses a biometry-gated item because we lack keychain-access-groups.
MISSING_ENTITLEMENT = -34018
#: errSecInteractionNotAllowed: the item exists but needs authentication.
INTERACTION_NOT_ALLOWED = -25308

SERVICE = "com.bharanishraj.daybook"
ACCOUNT = "master-key"
PROMPT = "unlock your diary"

ENFORCED = "enforced"
CONVENIENCE = "convenience"


@dataclass(frozen=True)
class Availability:
    usable: bool
    #: ENFORCED, CONVENIENCE, or "" when Touch ID cannot be used at all.
    tier: str = ""
    reason: str = ""

    @property
    def enforced(self) -> bool:
        return self.tier == ENFORCED

    def describe(self) -> str:
        if not self.usable:
            return self.reason or "unavailable"
        if self.enforced:
            return "enforced by the keychain"
        return "convenience only; your password is the real protection"


def _frameworks():
    """Import the pyobjc bits lazily so non-macOS installs stay importable."""
    if sys.platform != "darwin":
        raise RuntimeError("Touch ID is only available on macOS")
    import LocalAuthentication  # noqa: PLC0415
    import Security  # noqa: PLC0415

    return LocalAuthentication, Security


def _access_control(Security):
    control, error = Security.SecAccessControlCreateWithFlags(
        None,
        # Readable only while this Mac is unlocked, never synced to iCloud and
        # never restored onto another machine from a backup.
        Security.kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
        Security.kSecAccessControlBiometryCurrentSet,
        None,
    )
    if control is None:
        raise RuntimeError(f"could not build access control: {error}")
    return control


def _scope(Security, *, protected: bool) -> dict:
    return {
        Security.kSecClass: Security.kSecClassGenericPassword,
        Security.kSecAttrService: SERVICE,
        Security.kSecAttrAccount: ACCOUNT,
        Security.kSecUseDataProtectionKeychain: protected,
    }


# --------------------------------------------------------------------------- #
# capability detection
# --------------------------------------------------------------------------- #


def biometrics_present() -> tuple[bool, str]:
    """Is there a usable fingerprint sensor with an enrolled finger?"""
    if sys.platform != "darwin":
        return False, "Touch ID needs macOS"
    try:
        LocalAuthentication, _ = _frameworks()
    except Exception as exc:  # noqa: BLE001
        return False, f"LocalAuthentication unavailable: {exc}"

    context = LocalAuthentication.LAContext.alloc().init()
    ok, error = context.canEvaluatePolicy_error_(
        LocalAuthentication.LAPolicyDeviceOwnerAuthenticationWithBiometrics, None
    )
    if ok:
        return True, ""
    detail = error.localizedDescription() if error is not None else "no enrolled fingerprints"
    return False, str(detail)


def supports_enforced() -> bool:
    """Can we create a genuinely enforced, biometry-gated Keychain item?

    Probes by writing a throwaway item to the data-protection keychain, which
    is the operation that fails without the entitlement. Writing never
    prompts, and the probe is removed immediately.
    """
    if sys.platform != "darwin":
        return False
    try:
        _, Security = _frameworks()
    except Exception:  # noqa: BLE001
        return False

    probe = {
        Security.kSecClass: Security.kSecClassGenericPassword,
        Security.kSecAttrService: SERVICE,
        Security.kSecAttrAccount: "capability-probe",
        Security.kSecUseDataProtectionKeychain: True,
    }
    Security.SecItemDelete(probe)
    try:
        status = Security.SecItemAdd(
            {**probe,
             Security.kSecValueData: b"probe",
             Security.kSecAttrAccessControl: _access_control(Security)},
            None,
        )
    except Exception:  # noqa: BLE001
        return False
    code = status[0] if isinstance(status, tuple) else status
    Security.SecItemDelete(probe)
    return code == 0


def availability() -> Availability:
    present, reason = biometrics_present()
    if not present:
        return Availability(False, "", reason)
    return Availability(True, ENFORCED if supports_enforced() else CONVENIENCE)


# --------------------------------------------------------------------------- #
# storage
# --------------------------------------------------------------------------- #


def current_tier() -> str | None:
    """Which tier the stored key is actually using, or None if not enrolled."""
    if sys.platform != "darwin":
        return None
    try:
        _, Security = _frameworks()
    except Exception:  # noqa: BLE001
        return None
    for protected, tier in ((True, ENFORCED), (False, CONVENIENCE)):
        status, _ = Security.SecItemCopyMatching(
            {**_scope(Security, protected=protected),
             Security.kSecReturnAttributes: True,
             Security.kSecUseAuthenticationUI: Security.kSecUseAuthenticationUIFail},
            None,
        )
        code = status[0] if isinstance(status, tuple) else status
        if code in (0, INTERACTION_NOT_ALLOWED):
            return tier
    return None


def is_enrolled() -> bool:
    return current_tier() is not None


def store(master_key: bytes) -> str:
    """Save the master key for Touch ID. Returns the tier actually achieved."""
    _, Security = _frameworks()
    forget()

    status = Security.SecItemAdd(
        {**_scope(Security, protected=True),
         Security.kSecValueData: master_key,
         Security.kSecAttrAccessControl: _access_control(Security),
         Security.kSecAttrLabel: "Daybook master key"},
        None,
    )
    code = status[0] if isinstance(status, tuple) else status
    if code == 0:
        return ENFORCED
    if code != MISSING_ENTITLEMENT:
        raise RuntimeError(f"Keychain refused to store the key (OSStatus {code})")

    # Fall back to the legacy keychain. No access control is attached: the
    # legacy keychain ignores it, and a flag that does nothing would only
    # misrepresent how well the key is protected.
    status = Security.SecItemAdd(
        {**_scope(Security, protected=False),
         Security.kSecValueData: master_key,
         Security.kSecAttrLabel: "Daybook master key (convenience unlock)"},
        None,
    )
    code = status[0] if isinstance(status, tuple) else status
    if code != 0:
        raise RuntimeError(f"Keychain refused to store the key (OSStatus {code})")
    return CONVENIENCE


def _authenticate(reason: str) -> None:
    """Block on a real Touch ID check. Raises PermissionError if it fails."""
    LocalAuthentication, _ = _frameworks()
    context = LocalAuthentication.LAContext.alloc().init()
    policy = LocalAuthentication.LAPolicyDeviceOwnerAuthenticationWithBiometrics

    done = threading.Event()
    outcome: dict[str, object] = {}

    def reply(success, error) -> None:
        outcome["success"] = bool(success)
        outcome["error"] = error
        done.set()

    context.evaluatePolicy_localizedReason_reply_(policy, reason, reply)
    if not done.wait(timeout=60):
        raise PermissionError("Touch ID timed out")
    if not outcome.get("success"):
        error = outcome.get("error")
        detail = error.localizedDescription() if error is not None else "authentication failed"
        raise PermissionError(str(detail))


def retrieve(prompt: str = PROMPT) -> bytes:
    """Read the master key back, after a fingerprint.

    Raises ``PermissionError`` when the user cancels or fails the check, and
    ``LookupError`` when nothing is enrolled.
    """
    _, Security = _frameworks()
    tier = current_tier()
    if tier is None:
        raise LookupError("no Touch ID key stored for this diary")

    if tier == CONVENIENCE:
        # The legacy keychain will not check anything, so we must.
        _authenticate(prompt)

    status, data = Security.SecItemCopyMatching(
        {**_scope(Security, protected=tier == ENFORCED),
         Security.kSecReturnData: True,
         Security.kSecUseOperationPrompt: prompt},
        None,
    )
    code = status[0] if isinstance(status, tuple) else status
    if code == 0 and data is not None:
        return bytes(data)
    if code == Security.errSecItemNotFound:
        raise LookupError("no Touch ID key stored for this diary")
    # -128 is userCanceled, -25293 is auth failed. Both mean "use the password".
    raise PermissionError(f"Touch ID did not authorise the unlock (OSStatus {code})")


def forget() -> None:
    """Remove the stored key from both keychains. Safe when nothing is stored."""
    if sys.platform != "darwin":
        return
    try:
        _, Security = _frameworks()
    except Exception:  # noqa: BLE001
        return
    for protected in (True, False):
        Security.SecItemDelete(_scope(Security, protected=protected))
