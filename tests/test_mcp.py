"""The MCP server, driven in-process through the official client."""

import asyncio

import pytest
from mcp import Client

from daybook import config, db


@pytest.fixture()
def plain_diary(tmp_path, monkeypatch):
    monkeypatch.setenv("DAYBOOK_DB", str(tmp_path / "mcp.db"))
    monkeypatch.setenv("DAYBOOK_HOME", str(tmp_path))
    # Never reach a real `day serve` on this machine.
    monkeypatch.setattr(config, "DEFAULT_PORT", 1)
    db.init()
    return tmp_path


def run(coro):
    return asyncio.run(coro)


async def _call(server, name, args=None):
    async with Client(server) as c:
        return await c.call_tool(name, args or {})


@pytest.mark.parametrize("local", [True, False])
def test_log_then_read_back(plain_diary, local):
    from daybook.mcp_server import build_server

    server = build_server(local=local)

    async def scenario():
        async with Client(server) as c:
            added = await c.call_tool("daybook_add_entry", {
                "text": "Shipped the MCP server. Tools, resources and prompts.",
                "fields": {"project": "daybook", "status": "done"},
            })
            assert not added.is_error, added.content
            entry = added.structured_content
            assert entry["title"] == "Shipped the MCP server"
            assert entry["fields"] == {"project": "daybook", "status": "done"}

            today = await c.call_tool("daybook_get_entries", {})
            assert [e["id"] for e in today.structured_content["result"]] == [entry["id"]]

            found = await c.call_tool("daybook_search_entries", {"query": "resources"})
            assert len(found.structured_content["result"]) == 1

            res = await c.read_resource("daybook://today")
            assert "Shipped the MCP server" in res.contents[0].text

    run(scenario())
    server._daybook_gateway.direct.close()


def test_every_tool_declares_all_four_hints(plain_diary):
    from daybook.mcp_server import build_server

    async def scenario():
        async with Client(build_server(local=True)) as c:
            tools = (await c.list_tools()).tools
            names = {t.name for t in tools}
            assert names == {"daybook_list_tenants", "daybook_add_entry", "daybook_get_entries",
                             "daybook_search_entries", "daybook_update_entry",
                             "daybook_delete_entry", "daybook_stats"}
            for t in tools:
                a = t.annotations
                assert None not in (a.read_only_hint, a.destructive_hint,
                                    a.idempotent_hint, a.open_world_hint), t.name
                assert a.open_world_hint is False
            ro = {t.name for t in tools if t.annotations.read_only_hint}
            assert ro == {"daybook_list_tenants", "daybook_get_entries",
                          "daybook_search_entries", "daybook_stats"}

    run(scenario())


def test_only_shared_tenants_are_visible(plain_diary):
    from daybook import mcp_server

    server = mcp_server.build_server(local=True)

    async def scenario():
        async with Client(server) as c:
            tenants = await c.call_tool("daybook_list_tenants", {})
            assert [t["slug"] for t in tenants.structured_content["result"]] == ["work"]
            denied = await c.call_tool("daybook_add_entry", {"text": "Slept badly.", "tenant": "personal"})
            assert denied.is_error
            assert "day mcp share personal" in denied.content[0].text

    run(scenario())
    mcp_server.set_shared_tenants(["work", "personal"])

    async def after():
        async with Client(server) as c:
            ok = await c.call_tool("daybook_add_entry", {"text": "Slept badly.", "tenant": "personal"})
            assert not ok.is_error

    run(after())


def test_delete_needs_confirmation(plain_diary):
    from daybook.mcp_server import build_server

    server = build_server(local=True)

    async def scenario():
        async with Client(server) as c:
            entry = (await c.call_tool("daybook_add_entry", {"text": "Temporary."})).structured_content
            first = await c.call_tool("daybook_delete_entry", {"entry_id": entry["id"]})
            assert first.is_error and "confirm=true" in first.content[0].text
            done = await c.call_tool("daybook_delete_entry", {"entry_id": entry["id"], "confirm": True})
            assert done.structured_content == {"deleted": entry["id"]}
            gone = await c.call_tool("daybook_update_entry", {"entry_id": entry["id"], "text": "x"})
            assert gone.is_error

    run(scenario())


def test_locked_encrypted_diary_says_how_to_unlock(tmp_path, monkeypatch):
    monkeypatch.setenv("DAYBOOK_HOME", str(tmp_path))
    monkeypatch.setenv("DAYBOOK_DB", str(tmp_path / "plain.db"))
    monkeypatch.setattr(config, "DEFAULT_PORT", 1)
    from daybook import keychain, keystore, unlock

    monkeypatch.setattr(keystore, "is_enrolled", lambda: False)
    monkeypatch.setattr(keychain, "is_enrolled", lambda: False)
    monkeypatch.setattr(keychain, "store", lambda key: keychain.CONVENIENCE)
    session, _ = unlock.create("a long test password")
    session.close()

    from daybook.mcp_server import build_server

    result = run(_call(build_server(local=False), "daybook_get_entries"))
    assert result.is_error
    text = result.content[0].text
    assert "day serve" in text and "day keyring" in text


def test_stdio_server_prefers_a_running_daybook(plain_diary, monkeypatch):
    """With `day serve` up, the stdio server forwards instead of opening the diary."""
    from daybook import mcp_server

    calls = []

    class FakeApi:
        def tenants(self):
            calls.append("tenants")
            return [{"slug": "work", "name": "Work", "prompt": "", "fields": []}]

    monkeypatch.setattr(mcp_server.Gateway, "_running_server", lambda self: FakeApi())
    result = run(_call(mcp_server.build_server(local=False), "daybook_list_tenants"))
    assert not result.is_error
    assert calls == ["tenants"]
