"""Storage behaviour: isolation between tenants, search, stats, export."""

import pytest

from daybook import store
from daybook.tenants import ValidationError


def test_seeds_four_starter_tenants(conn):
    slugs = [t["slug"] for t in store.list_tenants(conn)]
    assert slugs == ["work", "personal", "health", "learning"]


def test_entries_are_isolated_per_tenant(conn):
    store.add_entry(conn, tenant="work", body="Fixed the judge", day="2026-09-10")
    store.add_entry(conn, tenant="personal", body="Called Appa", day="2026-09-10")

    work = store.list_entries(conn, tenant="work", day="2026-09-10")
    personal = store.list_entries(conn, tenant="personal", day="2026-09-10")

    assert [e["title"] for e in work] == ["Fixed the judge"]
    assert [e["title"] for e in personal] == ["Called Appa"]


def test_entry_rejects_field_from_a_different_tenant(conn):
    # 'mood' belongs to personal, not work. This is what a tag system cannot do.
    with pytest.raises(ValidationError, match="unknown field"):
        store.add_entry(conn, tenant="work", body="x", meta={"mood": "great"})


def test_title_is_derived_from_first_sentence(conn):
    entry = store.add_entry(
        conn, tenant="work", body="Shipped the CLI. Then wrote docs for it."
    )
    assert entry["title"] == "Shipped the CLI"
    assert entry["body"].startswith("Shipped the CLI. Then wrote")


def test_explicit_title_wins(conn):
    entry = store.add_entry(conn, tenant="work", body="long body here", title="Short")
    assert entry["title"] == "Short"


def test_unknown_tenant_names_the_alternatives(conn):
    with pytest.raises(store.NotFound, match="have: work, personal"):
        store.add_entry(conn, tenant="nope", body="x")


def test_search_is_scoped_to_tenant(conn):
    store.add_entry(conn, tenant="work", body="pgvector index tuning")
    store.add_entry(conn, tenant="learning", body="pgvector recall tradeoffs")

    assert len(store.list_entries(conn, query="pgvector")) == 2
    assert len(store.list_entries(conn, tenant="work", query="pgvector")) == 1


def test_search_reflects_edits(conn):
    entry = store.add_entry(conn, tenant="work", body="original wording")
    store.update_entry(conn, entry["id"], body="replaced wording", title="replaced wording")
    assert store.list_entries(conn, query="original") == []
    assert len(store.list_entries(conn, query="replaced")) == 1


def test_deleting_an_entry_clears_the_index(conn):
    entry = store.add_entry(conn, tenant="work", body="ephemeral note")
    store.delete_entry(conn, entry["id"])
    assert store.list_entries(conn, query="ephemeral") == []


def test_moving_tenant_revalidates_meta(conn):
    entry = store.add_entry(conn, tenant="work", body="x", meta={"status": "done"})
    # 'status' is meaningless in health, so the move drops it rather than carrying junk.
    moved = store.update_entry(conn, entry["id"], tenant="health")
    assert moved["tenant"] == "health"
    assert moved["meta"] == {}


def test_stats_group_by_the_tenants_own_field(conn):
    store.add_entry(conn, tenant="work", body="a", minutes=60, meta={"project": "courtroom"})
    store.add_entry(conn, tenant="work", body="b", minutes=30, meta={"project": "courtroom"})
    store.add_entry(conn, tenant="work", body="c", minutes=45, meta={"project": "prr"})

    summary = store.stats(conn, "work")
    assert summary["group_key"] == "project"
    assert summary["minutes"] == 135
    assert summary["breakdown"][0] == {"key": "courtroom", "minutes": 90}


def test_streak_counts_consecutive_days_only(conn):
    for day in ("2026-09-08", "2026-09-09", "2026-09-10"):
        store.add_entry(conn, tenant="work", body="x", day=day)
    store.add_entry(conn, tenant="work", body="x", day="2026-09-05")

    assert store.stats(conn, "work", day="2026-09-10")["streak"] == 3


def test_day_pips_lists_tenants_per_day(conn):
    store.add_entry(conn, tenant="work", body="x", day="2026-09-10")
    store.add_entry(conn, tenant="health", body="y", day="2026-09-10")
    store.add_entry(conn, tenant="work", body="z", day="2026-09-11")

    pips = store.day_pips(conn, "2026-09-10", "2026-09-11")
    assert set(pips["2026-09-10"]) == {"work", "health"}
    assert pips["2026-09-11"] == ["work"]


def test_custom_tenant_carries_its_own_schema(conn):
    store.create_tenant(
        conn, slug="side", name="Side Project", color="#123456",
        fields=[{"key": "repo", "type": "text"}, {"key": "phase", "type": "select",
                 "options": ["spike", "build", "ship"]}],
    )
    entry = store.add_entry(conn, tenant="side", body="scaffolded", meta={"repo": "daybook", "phase": "build"})
    assert entry["meta"] == {"repo": "daybook", "phase": "build"}
    with pytest.raises(ValidationError):
        store.add_entry(conn, tenant="side", body="x", meta={"phase": "done"})


def test_duplicate_tenant_slug_is_refused(conn):
    with pytest.raises(ValidationError, match="already exists"):
        store.create_tenant(conn, slug="work", name="Work Again")


def test_deleting_a_tenant_removes_its_entries(conn):
    store.add_entry(conn, tenant="health", body="run")
    store.add_entry(conn, tenant="health", body="gym")
    assert store.delete_tenant(conn, "health") == 2
    assert [t["slug"] for t in store.list_tenants(conn)] == ["work", "personal", "learning"]


def test_export_includes_body_and_fields(conn):
    store.add_entry(conn, tenant="work", body="Fixed rule versioning bug in the judge.",
                    day="2026-09-10", minutes=95, meta={"project": "courtroom", "status": "done"})
    text = store.export_markdown(conn, tenant="work")
    assert "2026-09-10" in text
    assert "courtroom" in text
    assert "minutes: 95" in text


def test_export_handles_no_entries(conn):
    assert "No entries" in store.export_markdown(conn, tenant="work")
