"""The API guard: token, Host and Origin checks, and the web UI cookie."""

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def app_and_token(tmp_path, monkeypatch):
    monkeypatch.setenv("DAYBOOK_DB", str(tmp_path / "api.db"))
    monkeypatch.setenv("DAYBOOK_HOME", str(tmp_path))
    from daybook import config
    from daybook.api import create_app

    return create_app(), config.api_token()


def test_token_file_is_private(tmp_path, monkeypatch):
    import os
    import sys

    monkeypatch.setenv("DAYBOOK_HOME", str(tmp_path))
    from daybook import config

    token = config.api_token()
    assert len(token) >= 32
    assert config.api_token() == token  # stable once created
    if sys.platform != "win32":
        assert oct(os.stat(config.token_path()).st_mode & 0o777) == "0o600"


def test_api_needs_the_token(app_and_token):
    app, token = app_and_token
    with TestClient(app, base_url="http://127.0.0.1") as c:
        assert c.get("/api/tenants").status_code == 401
        assert c.get("/api/tenants", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert c.get("/api/tenants", headers={"Authorization": f"Bearer {token}"}).status_code == 200
        assert c.get("/healthz").status_code == 200  # open: says nothing about the diary


def test_foreign_host_is_rejected_even_with_the_token(app_and_token):
    """DNS rebinding: evil.example resolves to 127.0.0.1."""
    app, token = app_and_token
    with TestClient(app, base_url="http://evil.example:8420") as c:
        res = c.get("/api/tenants", headers={"Authorization": f"Bearer {token}"})
        assert res.status_code == 421


def test_foreign_origin_is_rejected(app_and_token):
    app, token = app_and_token
    with TestClient(app, base_url="http://127.0.0.1:8420") as c:
        res = c.get("/api/tenants", headers={"Authorization": f"Bearer {token}",
                                             "Origin": "https://evil.example"})
        assert res.status_code == 403
        same = c.get("/api/tenants", headers={"Authorization": f"Bearer {token}",
                                              "Origin": "http://127.0.0.1:8420"})
        assert same.status_code == 200


def test_ui_link_sets_a_strict_cookie_and_the_ui_then_works(app_and_token):
    app, token = app_and_token
    with TestClient(app, base_url="http://127.0.0.1") as c:
        assert c.get("/").status_code == 401  # no token: the locked page
        res = c.get(f"/?token={token}", follow_redirects=False)
        assert res.status_code == 303
        cookie = res.headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=strict" in cookie
        assert c.get("/").status_code == 200
        assert c.get("/api/tenants").status_code == 200  # the cookie now authorises


def test_mcp_endpoint_is_behind_the_token(app_and_token):
    app, token = app_and_token
    with TestClient(app, base_url="http://127.0.0.1") as c:
        assert c.post("/mcp", json={}).status_code == 401
