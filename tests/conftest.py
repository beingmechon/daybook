import pytest

from daybook import db


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    """A fresh seeded database per test."""
    target = tmp_path / "test.db"
    monkeypatch.setenv("DAYBOOK_DB", str(target))
    db.init(target)
    connection = db.connect(target)
    yield connection
    connection.close()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("DAYBOOK_DB", str(tmp_path / "api.db"))
    monkeypatch.setenv("DAYBOOK_HOME", str(tmp_path))
    from daybook import config
    from daybook.api import create_app

    token = config.api_token()
    with TestClient(create_app(), base_url="http://127.0.0.1",
                    headers={"Authorization": f"Bearer {token}"}) as c:
        yield c
