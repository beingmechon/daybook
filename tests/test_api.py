"""HTTP surface: status codes, validation errors, and the served UI."""


def test_lists_seeded_tenants(client):
    body = client.get("/api/tenants").json()
    assert [t["slug"] for t in body] == ["work", "personal", "health", "learning"]


def test_create_and_read_an_entry(client):
    created = client.post("/api/entries", json={
        "tenant": "work", "body": "Shipped the API", "minutes": 45,
        "meta": {"project": "daybook", "status": "done"},
    })
    assert created.status_code == 201
    entry = created.json()
    assert entry["tenant"] == "work"
    assert entry["meta"]["status"] == "done"

    listed = client.get(f"/api/entries?tenant=work&day={entry['day']}").json()
    assert [e["id"] for e in listed] == [entry["id"]]


def test_cross_tenant_field_is_a_400_not_a_500(client):
    res = client.post("/api/entries", json={
        "tenant": "work", "body": "x", "meta": {"mood": "great"},
    })
    assert res.status_code == 400
    assert "unknown field" in res.json()["detail"]


def test_bad_select_value_is_rejected_with_the_options(client):
    res = client.post("/api/entries", json={
        "tenant": "work", "body": "x", "meta": {"status": "shipped"},
    })
    assert res.status_code == 400
    assert "done" in res.json()["detail"]


def test_unknown_tenant_is_404(client):
    res = client.post("/api/entries", json={"tenant": "ghost", "body": "x"})
    assert res.status_code == 404


def test_delete_entry_returns_204_then_404(client):
    entry = client.post("/api/entries", json={"tenant": "personal", "body": "note"}).json()
    assert client.delete(f"/api/entries/{entry['id']}").status_code == 204
    assert client.delete(f"/api/entries/{entry['id']}").status_code == 404


def test_search_query_filters_entries(client):
    client.post("/api/entries", json={"tenant": "work", "body": "hnsw parameters"})
    client.post("/api/entries", json={"tenant": "work", "body": "sprint planning"})
    found = client.get("/api/entries?tenant=work&q=hnsw").json()
    assert len(found) == 1


def test_stats_endpoint_reports_group_key(client):
    client.post("/api/entries", json={
        "tenant": "learning", "body": "read the AGE docs", "minutes": 40,
        "meta": {"topic": "context-graphs", "review": "3d"},
    })
    stats = client.get("/api/stats?tenant=learning").json()
    assert stats["group_key"] == "topic"
    assert stats["minutes"] == 40
    assert stats["breakdown"][0]["key"] == "context-graphs"


def test_create_tenant_with_custom_fields(client):
    res = client.post("/api/tenants", json={
        "slug": "reading", "name": "Reading", "color": "#8A5A2B",
        "prompt": "What did you read?",
        "fields": [{"key": "book", "type": "text"},
                   {"key": "format", "type": "select", "options": ["paper", "ebook"]}],
    })
    assert res.status_code == 201
    assert [f["key"] for f in res.json()["fields"]] == ["book", "format"]

    ok = client.post("/api/entries", json={
        "tenant": "reading", "body": "finished a chapter", "meta": {"format": "paper"}})
    assert ok.status_code == 201
    bad = client.post("/api/entries", json={
        "tenant": "reading", "body": "x", "meta": {"format": "audio"}})
    assert bad.status_code == 400


def test_duplicate_tenant_slug_is_400(client):
    assert client.post("/api/tenants", json={"slug": "work", "name": "Work"}).status_code == 400


def test_patch_tenant_updates_fields(client):
    res = client.patch("/api/tenants/health", json={
        "fields": [{"key": "kind", "type": "select", "options": ["run", "swim"]}]})
    assert [f["options"] for f in res.json()["fields"]] == [["run", "swim"]]


def test_delete_tenant_reports_entry_count(client):
    client.post("/api/entries", json={"tenant": "health", "body": "run"})
    assert client.delete("/api/tenants/health").json() == {"deleted_entries": 1}
    assert client.get("/api/tenants").json().__len__() == 3


def test_days_endpoint_returns_pips(client):
    client.post("/api/entries", json={"tenant": "work", "body": "x", "day": "2026-09-10"})
    body = client.get("/api/days?since=2026-09-07&until=2026-09-13").json()
    assert body["2026-09-10"] == ["work"]


def test_export_returns_markdown(client):
    client.post("/api/entries", json={
        "tenant": "work", "body": "wrote the export", "day": "2026-09-10", "minutes": 20})
    text = client.get("/api/export?tenant=work").text
    assert "# Daybook" in text and "2026-09-10" in text


def test_index_page_is_served(client):
    res = client.get("/")
    assert res.status_code == 200
    assert "Daybook" in res.text


def test_static_assets_are_served(client):
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/app.css").status_code == 200


def test_values_endpoint_suggests_past_entries(client):
    client.post("/api/entries", json={
        "tenant": "work", "body": "a", "meta": {"project": "courtroom", "status": "done"}})
    client.post("/api/entries", json={
        "tenant": "work", "body": "b", "meta": {"project": "courtroom"}})
    client.post("/api/entries", json={
        "tenant": "work", "body": "c", "meta": {"project": "prr"}})

    values = client.get("/api/values?tenant=work").json()
    # Most used first, so the common project is the default suggestion.
    assert values["project"] == ["courtroom", "prr"]
    assert values["status"] == ["done"]


def test_values_endpoint_is_scoped_to_the_tenant(client):
    client.post("/api/entries", json={"tenant": "work", "body": "a", "meta": {"project": "prr"}})
    client.post("/api/entries", json={"tenant": "personal", "body": "b", "meta": {"tag": "family"}})

    assert client.get("/api/values?tenant=personal").json() == {"mood": [], "tag": ["family"]}


def test_values_endpoint_404s_for_unknown_tenant(client):
    assert client.get("/api/values?tenant=ghost").status_code == 404
