"""The unlock layer: session lifecycle, migration, and tier reporting."""

import pytest

from daybook import crypto, db, keychain, store, unlock


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("DAYBOOK_HOME", str(tmp_path))
    monkeypatch.setenv("DAYBOOK_DB", str(tmp_path / "daybook.db"))
    # Never touch the real login keychain from a test run.
    monkeypatch.setattr(keychain, "store", lambda key: keychain.CONVENIENCE)
    monkeypatch.setattr(keychain, "forget", lambda: None)
    monkeypatch.setattr(keychain, "is_enrolled", lambda: False)
    monkeypatch.setattr(keychain, "current_tier", lambda: None)
    monkeypatch.setattr(
        keychain, "availability",
        lambda: keychain.Availability(True, keychain.CONVENIENCE),
    )
    yield
    db.use_encrypted(None)


def test_status_before_setup():
    st = unlock.status()
    assert st.configured is False
    assert st.plaintext_entries == 0


def test_create_then_unlock_with_password():
    session, recovery = unlock.create("hunter2hunter2")
    with db.session() as conn:
        store.add_entry(conn, tenant="work", body="first entry")
    session.close()

    assert unlock.status().configured is True

    session = unlock.with_password("hunter2hunter2")
    try:
        with db.session() as conn:
            assert [e["title"] for e in store.list_entries(conn)] == ["first entry"]
    finally:
        session.close()


def test_unlock_with_recovery_key():
    session, recovery = unlock.create("hunter2hunter2")
    with db.session() as conn:
        store.add_entry(conn, tenant="personal", body="recovered")
    session.close()

    session = unlock.with_recovery_key(recovery)
    try:
        with db.session() as conn:
            assert len(store.list_entries(conn)) == 1
    finally:
        session.close()


def test_wrong_password_refused():
    session, _ = unlock.create("hunter2hunter2")
    session.close()
    with pytest.raises(crypto.BadPassword):
        unlock.with_password("not the password")


def test_cannot_create_twice():
    session, _ = unlock.create("hunter2hunter2")
    session.close()
    with pytest.raises(crypto.CryptoError, match="already has a password"):
        unlock.create("another one")


def test_changing_password_keeps_entries():
    session, recovery = unlock.create("hunter2hunter2")
    with db.session() as conn:
        store.add_entry(conn, tenant="work", body="survives a password change")
    session.change_password("a different one")
    session.close()

    with pytest.raises(crypto.BadPassword):
        unlock.with_password("hunter2hunter2")

    session = unlock.with_password("a different one")
    try:
        with db.session() as conn:
            assert len(store.list_entries(conn)) == 1
    finally:
        session.close()
    # The recovery key is unaffected by a password change.
    unlock.with_recovery_key(recovery).close()


def test_resetting_recovery_key_invalidates_the_old():
    session, old = unlock.create("hunter2hunter2")
    new = session.reset_recovery_key()
    session.close()

    with pytest.raises(crypto.BadPassword):
        unlock.with_recovery_key(old)
    unlock.with_recovery_key(new).close()


def test_plaintext_diary_is_migrated_on_setup():
    plain = unlock.plaintext_db_path()
    db.init(plain)
    with db.session(plain) as conn:
        store.add_entry(conn, tenant="work", body="written before encryption",
                        minutes=30, meta={"project": "legacy"})
        store.add_entry(conn, tenant="health", body="a run", meta={"kind": "run"})

    assert unlock.status().plaintext_entries == 2

    session, _ = unlock.create("hunter2hunter2")
    try:
        assert session.import_plaintext() == 2
        with db.session() as conn:
            titles = {e["title"] for e in store.list_entries(conn)}
            assert titles == {"written before encryption", "a run"}
            work = store.list_entries(conn, tenant="work")[0]
            assert work["meta"] == {"project": "legacy"}
    finally:
        session.close()


def test_closing_a_session_relocks_the_database():
    session, _ = unlock.create("hunter2hunter2")
    assert db.is_encrypted() is True
    session.close()
    assert db.is_encrypted() is False


def test_touch_id_key_from_another_diary_is_rejected(monkeypatch):
    """A stale Keychain entry must not open a diary it does not belong to."""
    session, _ = unlock.create("hunter2hunter2")
    session.close()

    stranger = crypto.new_master_key()
    forgotten = {"called": False}
    monkeypatch.setattr(keychain, "retrieve", lambda prompt=None: stranger)
    monkeypatch.setattr(keychain, "forget",
                        lambda: forgotten.__setitem__("called", True))

    with pytest.raises(crypto.BadPassword):
        unlock.with_touch_id()
    assert forgotten["called"] is True, "a stale key should be discarded"


def test_status_reports_the_touch_id_tier():
    st = unlock.status()
    assert st.touch_id_available is True
    assert st.touch_id_tier == keychain.CONVENIENCE
    assert st.as_dict()["touchIdTier"] == keychain.CONVENIENCE
