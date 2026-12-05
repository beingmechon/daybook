"""The desktop bridge: quick-log capture, clipboard, and shortcut parsing.

The window itself needs a run loop, so what is tested here is everything the
window calls into. That is where a real bug would be: pressing the shortcut
is the easy half.
"""

from __future__ import annotations

import pytest

from daybook import db, hotkey, keychain, store, unlock


@pytest.fixture()
def bridge(tmp_path, monkeypatch):
    monkeypatch.setenv("DAYBOOK_HOME", str(tmp_path))
    monkeypatch.setenv("DAYBOOK_DB", str(tmp_path / "daybook.db"))
    monkeypatch.setattr(keychain, "store", lambda key: keychain.CONVENIENCE)
    monkeypatch.setattr(keychain, "forget", lambda: None)
    monkeypatch.setattr(keychain, "is_enrolled", lambda: False)
    monkeypatch.setattr(keychain, "current_tier", lambda: None)
    monkeypatch.setattr(
        keychain, "availability",
        lambda: keychain.Availability(True, keychain.CONVENIENCE),
    )

    pytest.importorskip("webview", reason="needs the desktop extra (pywebview)")
    from daybook.desktop import Bridge

    instance = Bridge()
    yield instance
    if instance.session is not None:
        instance.session.close()
    db.use_encrypted(None)


def _unlock(bridge) -> None:
    session, _ = unlock.create("hunter2hunter2")
    bridge.session = session


# --------------------------------------------------------------------------- #
# quick log
# --------------------------------------------------------------------------- #


def test_quick_status_reports_locked_before_unlock(bridge):
    assert bridge.quick_status() == {"ok": True, "locked": True}


def test_quick_status_lists_tenants_once_unlocked(bridge):
    _unlock(bridge)
    status = bridge.quick_status()
    assert status["locked"] is False
    assert [t["slug"] for t in status["tenants"]] == [
        "work", "personal", "health", "learning"
    ]
    # The window needs each tenant's own fields to draw its inputs.
    work = next(t for t in status["tenants"] if t["slug"] == "work")
    assert [f["key"] for f in work["fields"]] == ["project", "status"]


def test_quick_save_writes_an_entry(bridge):
    _unlock(bridge)
    result = bridge.quick_save("work", "Logged from the shortcut", 25,
                               {"project": "daybook", "status": "done"})
    assert result["ok"] is True
    assert result["tenant"] == "work"

    with db.session() as conn:
        entries = store.list_entries(conn, tenant="work")
    assert [e["title"] for e in entries] == ["Logged from the shortcut"]
    assert entries[0]["minutes"] == 25
    assert entries[0]["meta"] == {"project": "daybook", "status": "done"}


def test_quick_save_refuses_when_locked(bridge):
    result = bridge.quick_save("work", "should not land", None, {})
    assert result["ok"] is False
    assert "locked" in result["error"].lower()


def test_quick_save_enforces_the_tenant_schema(bridge):
    _unlock(bridge)
    result = bridge.quick_save("work", "x", None, {"mood": "great"})
    assert result["ok"] is False
    assert "unknown field" in result["error"]


def test_quick_save_rejects_an_unknown_tenant(bridge):
    _unlock(bridge)
    result = bridge.quick_save("ghost", "x", None, {})
    assert result["ok"] is False


def test_quick_save_remembers_the_last_tenant(bridge):
    _unlock(bridge)
    bridge.quick_save("health", "a run", 30, {"kind": "run"})
    # Next time the window opens it should land on the tenant last used.
    assert bridge.quick_status()["last"] == "health"


def test_quick_save_handles_blank_minutes(bridge):
    _unlock(bridge)
    assert bridge.quick_save("personal", "no duration", None, {})["ok"] is True
    assert bridge.quick_save("personal", "empty string", "", {})["ok"] is True


def test_quick_values_suggests_past_entries(bridge):
    _unlock(bridge)
    bridge.quick_save("work", "a", None, {"project": "courtroom"})
    bridge.quick_save("work", "b", None, {"project": "courtroom"})
    bridge.quick_save("work", "c", None, {"project": "prr"})

    values = bridge.quick_values("work")
    assert values["ok"] is True
    assert values["values"]["project"] == ["courtroom", "prr"]


def test_quick_close_is_safe_with_no_window(bridge):
    assert bridge.quick_close() == {"ok": True}


def test_lock_now_closes_the_session(bridge):
    _unlock(bridge)
    assert db.is_encrypted() is True
    bridge.lock_now()
    assert bridge.session is None
    assert db.is_encrypted() is False


# --------------------------------------------------------------------------- #
# shortcut parsing
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("shortcut", "expected"),
    [
        ("cmd+shift+d", (2, hotkey.CMD | hotkey.SHIFT)),
        ("ctrl+alt+space", (49, hotkey.CONTROL | hotkey.OPTION)),
        ("CMD+SHIFT+D", (2, hotkey.CMD | hotkey.SHIFT)),
        ("cmd + shift + d", (2, hotkey.CMD | hotkey.SHIFT)),
    ],
)
def test_shortcut_parsing(shortcut, expected):
    assert hotkey.parse(shortcut) == expected


@pytest.mark.parametrize(
    "shortcut",
    ["d", "", "cmd+", "cmd+f13", "meta+d"],
)
def test_bad_shortcuts_are_rejected(shortcut):
    with pytest.raises(hotkey.HotkeyError):
        hotkey.parse(shortcut)


def test_shortcut_description_uses_menu_order():
    assert hotkey.describe("cmd+shift+d") == "⇧⌘D"
    assert hotkey.describe("ctrl+alt+space") == "⌃⌥SPACE"
