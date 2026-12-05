"""Key wrapping, recovery keys, and the encrypted file format."""

import json
import sys

import pytest

from daybook import crypto


def test_password_round_trip(tmp_path):
    vault, master, recovery = crypto.Vault.create(tmp_path / "v.json", "correct horse")
    assert len(master) == 32
    reloaded = crypto.Vault.load(tmp_path / "v.json")
    assert reloaded.unlock("correct horse") == master
    assert reloaded.unlock_with_recovery(recovery) == master


def test_wrong_password_is_rejected(tmp_path):
    crypto.Vault.create(tmp_path / "v.json", "right")
    vault = crypto.Vault.load(tmp_path / "v.json")
    with pytest.raises(crypto.BadPassword):
        vault.unlock("wrong")


def test_master_key_never_appears_in_the_vault_file(tmp_path):
    path = tmp_path / "v.json"
    # A long password: a 2-byte one appears in random base64 by chance.
    password = "correct-horse-battery-staple"
    _, master, recovery = crypto.Vault.create(path, password)
    raw = path.read_bytes()
    assert master not in raw
    assert recovery.encode() not in raw
    assert password.encode() not in raw


def test_recovery_key_shape_and_entropy():
    key = crypto.new_recovery_key()
    groups = key.split("-")
    assert len(groups) == crypto.RECOVERY_GROUPS
    assert all(len(g) == crypto.RECOVERY_GROUP_LEN for g in groups)
    assert len({crypto.new_recovery_key() for _ in range(50)}) == 50


def test_recovery_key_survives_being_retyped(tmp_path):
    _, master, recovery = crypto.Vault.create(tmp_path / "v.json", "pw")
    vault = crypto.Vault.load(tmp_path / "v.json")
    mangled = recovery.lower().replace("-", " ")
    assert vault.unlock_with_recovery(mangled) == master


def test_confusable_characters_are_folded():
    assert crypto.canonical_recovery_key("il o u") == crypto.canonical_recovery_key("11 0 V")


def test_changing_password_keeps_the_master_key(tmp_path):
    path = tmp_path / "v.json"
    vault, master, recovery = crypto.Vault.create(path, "old")
    vault.set_password(master, "new")

    reloaded = crypto.Vault.load(path)
    assert reloaded.unlock("new") == master
    with pytest.raises(crypto.BadPassword):
        reloaded.unlock("old")
    # The recovery key is untouched by a password change.
    assert reloaded.unlock_with_recovery(recovery) == master


def test_resetting_recovery_key_invalidates_the_old_one(tmp_path):
    path = tmp_path / "v.json"
    vault, master, old = crypto.Vault.create(path, "pw")
    new = vault.reset_recovery_key(master)

    reloaded = crypto.Vault.load(path)
    assert reloaded.unlock_with_recovery(new) == master
    with pytest.raises(crypto.BadPassword):
        reloaded.unlock_with_recovery(old)


def test_verify_rejects_a_key_from_another_diary(tmp_path):
    _, master_a, _ = crypto.Vault.create(tmp_path / "a.json", "pw")
    vault_b, _, _ = crypto.Vault.create(tmp_path / "b.json", "pw")
    with pytest.raises(crypto.BadPassword):
        vault_b.verify(master_a)


def test_relabelling_a_wrapper_is_detected(tmp_path):
    """The wrapper's kind is authenticated, so it cannot be swapped in the file."""
    path = tmp_path / "v.json"
    _, _, recovery = crypto.Vault.create(path, "pw")
    data = json.loads(path.read_text())
    # Drop the real password wrapper and relabel the recovery one in its place,
    # so the recovery key is the only thing that could unlock as a password.
    recovery_wrapper = next(w for w in data["wrappers"] if w["kind"] == "recovery")
    recovery_wrapper["kind"] = "password"
    data["wrappers"] = [recovery_wrapper]
    path.write_text(json.dumps(data))

    vault = crypto.Vault.load(path)
    with pytest.raises(crypto.BadPassword):
        vault.unlock(crypto.canonical_recovery_key(recovery), kind="password")


def test_tampering_with_a_wrapper_blob_is_detected(tmp_path):
    path = tmp_path / "v.json"
    crypto.Vault.create(path, "pw")
    data = json.loads(path.read_text())
    blob = bytearray(crypto.base64.b64decode(data["wrappers"][0]["blob"]))
    blob[-1] ^= 0x01
    data["wrappers"][0]["blob"] = crypto.base64.b64encode(bytes(blob)).decode()
    path.write_text(json.dumps(data))

    vault = crypto.Vault.load(path)
    with pytest.raises(crypto.BadPassword):
        vault.unlock("pw", kind="password")


def test_ciphertext_is_authenticated():
    key = crypto.new_master_key()
    blob = bytearray(crypto.encrypt(key, b"secret"))
    blob[-1] ^= 0x01
    with pytest.raises(crypto.BadPassword):
        crypto.decrypt(key, bytes(blob))


def test_encryption_is_nondeterministic():
    key = crypto.new_master_key()
    assert crypto.encrypt(key, b"same") != crypto.encrypt(key, b"same")


def test_associated_data_is_bound():
    key = crypto.new_master_key()
    blob = crypto.encrypt(key, b"x", associated=b"one")
    with pytest.raises(crypto.BadPassword):
        crypto.decrypt(key, blob, associated=b"two")


def test_unsupported_vault_version_is_refused(tmp_path):
    path = tmp_path / "v.json"
    crypto.Vault.create(path, "pw")
    data = json.loads(path.read_text())
    data["version"] = 99
    path.write_text(json.dumps(data))
    with pytest.raises(crypto.VaultCorrupt, match="unsupported vault version"):
        crypto.Vault.load(path)


def test_empty_password_is_refused(tmp_path):
    with pytest.raises(crypto.CryptoError):
        crypto.Vault.create(tmp_path / "v.json", "")


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no POSIX mode bits; NTFS ACLs apply")
def test_vault_file_is_owner_only(tmp_path):
    path = tmp_path / "v.json"
    crypto.Vault.create(path, "pw")
    assert path.stat().st_mode & 0o077 == 0
