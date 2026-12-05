"""Keychain behaviour.

Most of this writes to the real login keychain, so it is opt-in:

    DAYBOOK_KEYCHAIN_TESTS=1 uv run pytest tests/test_keychain.py

The interesting one is ``test_legacy_keychain_does_not_enforce_access_control``.
It pins down the reason this module has two tiers at all: the legacy keychain
accepts a biometric access control and then ignores it. If a future macOS
starts enforcing it, that test fails and the fallback can be simplified.
"""

from __future__ import annotations

import os
import sys

import pytest

pytestmark = [
    pytest.mark.skipif(sys.platform != "darwin", reason="macOS only"),
    pytest.mark.skipif(
        os.environ.get("DAYBOOK_KEYCHAIN_TESTS") != "1",
        reason="writes to the real login keychain; set DAYBOOK_KEYCHAIN_TESTS=1",
    ),
]

SERVICE = "com.bharanishraj.daybook.test"
ACCOUNT = "probe"


@pytest.fixture()
def security():
    Security = pytest.importorskip("Security")
    yield Security
    for protected in (True, False):
        Security.SecItemDelete({
            Security.kSecClass: Security.kSecClassGenericPassword,
            Security.kSecAttrService: SERVICE,
            Security.kSecAttrAccount: ACCOUNT,
            Security.kSecUseDataProtectionKeychain: protected,
        })


def _control(Security):
    control, _ = Security.SecAccessControlCreateWithFlags(
        None,
        Security.kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
        Security.kSecAccessControlBiometryCurrentSet,
        None,
    )
    return control


def test_legacy_keychain_does_not_enforce_access_control(security):
    """The finding that shaped this module.

    Writing a biometry-gated item to the legacy keychain succeeds, and then
    reading it back with authentication forbidden *also* succeeds. The access
    control is decorative there, which is why the convenience tier runs its
    own LocalAuthentication check instead of trusting the flag.
    """
    Security = security
    base = {
        Security.kSecClass: Security.kSecClassGenericPassword,
        Security.kSecAttrService: SERVICE,
        Security.kSecAttrAccount: ACCOUNT,
        Security.kSecUseDataProtectionKeychain: False,
    }
    status = Security.SecItemAdd(
        {**base, Security.kSecValueData: b"secret",
         Security.kSecAttrAccessControl: _control(Security)},
        None,
    )
    code = status[0] if isinstance(status, tuple) else status
    assert code == 0, "the legacy keychain should accept the access control"

    status, data = Security.SecItemCopyMatching(
        {**base,
         Security.kSecReturnData: True,
         Security.kSecUseAuthenticationUI: Security.kSecUseAuthenticationUIFail},
        None,
    )
    code = status[0] if isinstance(status, tuple) else status
    assert code == 0 and data is not None, (
        "macOS now enforces access control on the legacy keychain. "
        "The convenience tier in daybook.keychain can be simplified."
    )


def test_data_protection_keychain_requires_the_entitlement(security):
    """Unsigned, the enforced tier must be refused rather than silently downgraded."""
    from daybook import keychain

    Security = security
    status = Security.SecItemAdd(
        {
            Security.kSecClass: Security.kSecClassGenericPassword,
            Security.kSecAttrService: SERVICE,
            Security.kSecAttrAccount: ACCOUNT,
            Security.kSecUseDataProtectionKeychain: True,
            Security.kSecValueData: b"secret",
            Security.kSecAttrAccessControl: _control(Security),
        },
        None,
    )
    code = status[0] if isinstance(status, tuple) else status
    assert code in (0, keychain.MISSING_ENTITLEMENT)
    if code == 0:
        pytest.skip("this build carries the entitlement; enforced tier available")


def test_store_reports_the_tier_it_achieved():
    from daybook import keychain

    tier = keychain.store(b"0" * 32)
    try:
        assert tier in (keychain.ENFORCED, keychain.CONVENIENCE)
        assert keychain.current_tier() == tier
        assert keychain.is_enrolled() is True
    finally:
        keychain.forget()
    assert keychain.is_enrolled() is False


def test_forget_clears_both_keychains():
    from daybook import keychain

    keychain.store(b"1" * 32)
    keychain.forget()
    assert keychain.current_tier() is None
