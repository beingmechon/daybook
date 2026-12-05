"""Cross-platform pieces: data folder, PID check, keyring store, client installers."""

import json
import os
import sys

import pytest

from daybook import clients, config, secure


def test_daybook_home_wins(tmp_path, monkeypatch):
    monkeypatch.setenv("DAYBOOK_HOME", str(tmp_path / "custom"))
    assert config.data_dir() == tmp_path / "custom"


def test_os_data_folder_when_no_legacy_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("DAYBOOK_HOME", raising=False)
    monkeypatch.setattr(config, "LEGACY_DIR", tmp_path / "missing")
    target = tmp_path / "os-data"
    import platformdirs

    monkeypatch.setattr(platformdirs, "user_data_path", lambda *a, **k: target)
    assert config.data_dir() == target


def test_pid_check_never_kills(monkeypatch):
    assert secure._pid_alive(os.getpid()) is True
    assert secure._pid_alive(0) is False
    if sys.platform != "win32":
        # The POSIX branch must not be used on Windows, where os.kill terminates.
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(secure, "_pid_alive_windows", lambda pid: "asked-kernel")
        assert secure._pid_alive(os.getpid()) == "asked-kernel"


class MemoryKeyring:
    def __init__(self):
        self.data = {}

    def set_password(self, s, a, p):
        self.data[(s, a)] = p

    def get_password(self, s, a):
        return self.data.get((s, a))

    def delete_password(self, s, a):
        self.data.pop((s, a))


def test_keyring_unlock_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("DAYBOOK_HOME", str(tmp_path))
    monkeypatch.setenv("DAYBOOK_DB", str(tmp_path / "plain.db"))
    from daybook import db, keychain, keystore, store, unlock

    ring = MemoryKeyring()
    monkeypatch.setattr(keystore, "_keyring", lambda: ring)
    monkeypatch.setattr(keychain, "is_enrolled", lambda: False)
    monkeypatch.setattr(keychain, "store", lambda key: keychain.CONVENIENCE)

    session, _ = unlock.create("a long test password")
    with db.session() as conn:
        store.add_entry(conn, tenant="work", body="Kept safe")
    assert unlock.unattended() is None  # nothing stored yet
    session.enable_keyring()
    session.close()

    again = unlock.unattended()
    assert again is not None
    with db.session() as conn:
        assert [e["title"] for e in store.list_entries(conn, tenant="work")] == ["Kept safe"]
    again.close()

    keystore.forget()
    assert unlock.unattended() is None


@pytest.mark.parametrize("key", ["claude-desktop", "kiro", "vscode", "cursor", "gemini", "windsurf"])
def test_json_installers_merge_and_keep_other_servers(tmp_path, monkeypatch, key):
    monkeypatch.setattr(clients, "_home", lambda: tmp_path)
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData"))
    client = clients.all_clients()[key]
    client.path.parent.mkdir(parents=True, exist_ok=True)
    client.path.write_text(json.dumps({client.root: {"other": {"command": "x"}}, "theme": "dark"}))

    clients.install(client, "/opt/day", ["mcp"])
    data = json.loads(client.path.read_text())
    assert data["theme"] == "dark"
    assert data[client.root]["other"] == {"command": "x"}
    assert data[client.root]["daybook"]["command"] == "/opt/day"
    assert data[client.root]["daybook"]["args"] == ["mcp"]
    if key == "vscode":
        assert data["servers"]["daybook"]["type"] == "stdio"
    assert client.path.with_suffix(client.path.suffix + ".bak").exists()


def test_installer_refuses_to_rewrite_commented_json(tmp_path, monkeypatch):
    monkeypatch.setattr(clients, "_home", lambda: tmp_path)
    client = clients.all_clients()["kiro"]
    client.path.parent.mkdir(parents=True)
    client.path.write_text('{ // my servers\n "mcpServers": {} }')
    with pytest.raises(ValueError, match="not plain JSON"):
        clients.install(client, "/opt/day", ["mcp"])
    assert "// my servers" in client.path.read_text()


def test_codex_toml_is_appended_once(tmp_path, monkeypatch):
    monkeypatch.setattr(clients, "_home", lambda: tmp_path)
    client = clients.all_clients()["codex"]
    client.path.parent.mkdir(parents=True)
    client.path.write_text('model = "gpt-5"\n')
    clients.install(client, "/opt/day", ["mcp"])
    text = client.path.read_text()
    assert text.startswith('model = "gpt-5"\n') and '[mcp_servers.daybook]' in text
    assert 'args = ["mcp"]' in text
    with pytest.raises(ValueError, match="already has"):
        clients.install(client, "/opt/day", ["mcp"])


def test_uvx_launch_command():
    assert clients.launch_command(use_uvx=True) == ("uvx", ["daybook-diary", "mcp"])
