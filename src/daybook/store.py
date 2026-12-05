"""Queries over the diary. Shared by the HTTP API and the CLI.

Keeping every read and write here means ``day log`` on the terminal and the
web composer go through identical validation and produce identical rows.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from . import db, tenants as tenant_mod

_ENTRY_SELECT = """
SELECT e.*, t.slug AS tenant_slug, t.name AS tenant_name, t.color AS tenant_color
FROM entries e JOIN tenants t ON t.id = e.tenant_id
"""


class NotFound(LookupError):
    """Raised when a slug or id does not resolve."""


# --------------------------------------------------------------------------- #
# tenants
# --------------------------------------------------------------------------- #


def list_tenants(conn: sqlite3.Connection, *, include_archived: bool = False) -> list[dict[str, Any]]:
    sql = "SELECT * FROM tenants"
    if not include_archived:
        sql += " WHERE archived = 0"
    sql += " ORDER BY position, id"
    return [db.row_to_tenant(r) for r in conn.execute(sql)]


def get_tenant(conn: sqlite3.Connection, slug: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM tenants WHERE slug = ?", (slug,)).fetchone()
    if row is None:
        known = ", ".join(t["slug"] for t in list_tenants(conn)) or "none yet"
        raise NotFound(f"no tenant '{slug}' (have: {known})")
    return db.row_to_tenant(row)


def create_tenant(
    conn: sqlite3.Connection,
    *,
    slug: str,
    name: str,
    color: str = "#2F5FD8",
    prompt: str = "",
    fields: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    slug = slug.strip().lower()
    if not slug:
        raise tenant_mod.ValidationError("slug cannot be empty")
    if conn.execute("SELECT 1 FROM tenants WHERE slug = ?", (slug,)).fetchone():
        raise tenant_mod.ValidationError(f"tenant '{slug}' already exists")
    schema = tenant_mod.normalise_fields(fields or [])
    position = (conn.execute("SELECT COALESCE(MAX(position), -1) FROM tenants").fetchone()[0]) + 1
    cur = conn.execute(
        """INSERT INTO tenants (slug, name, color, position, field_schema, prompt, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (slug, name.strip() or slug.title(), color, position, json.dumps(schema), prompt,
         datetime.now().isoformat(timespec="seconds")),
    )
    return db.row_to_tenant(
        conn.execute("SELECT * FROM tenants WHERE id = ?", (cur.lastrowid,)).fetchone()
    )


def update_tenant(conn: sqlite3.Connection, slug: str, **changes: Any) -> dict[str, Any]:
    tenant = get_tenant(conn, slug)
    sets, values = [], []
    for column, value in (
        ("name", changes.get("name")),
        ("color", changes.get("color")),
        ("prompt", changes.get("prompt")),
        ("position", changes.get("position")),
    ):
        if value is not None:
            sets.append(f"{column} = ?")
            values.append(value)
    if changes.get("fields") is not None:
        sets.append("field_schema = ?")
        values.append(json.dumps(tenant_mod.normalise_fields(changes["fields"])))
    if changes.get("archived") is not None:
        sets.append("archived = ?")
        values.append(1 if changes["archived"] else 0)
    if sets:
        values.append(tenant["id"])
        conn.execute(f"UPDATE tenants SET {', '.join(sets)} WHERE id = ?", values)
    return get_tenant(conn, slug)


def delete_tenant(conn: sqlite3.Connection, slug: str) -> int:
    """Remove a tenant and every entry in it. Returns entries deleted."""
    tenant = get_tenant(conn, slug)
    count = conn.execute(
        "SELECT COUNT(*) FROM entries WHERE tenant_id = ?", (tenant["id"],)
    ).fetchone()[0]
    conn.execute("DELETE FROM tenants WHERE id = ?", (tenant["id"],))
    return count


# --------------------------------------------------------------------------- #
# entries
# --------------------------------------------------------------------------- #


def add_entry(
    conn: sqlite3.Connection,
    *,
    tenant: str,
    body: str,
    title: str | None = None,
    day: str | None = None,
    at: str | None = None,
    minutes: int | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    record = get_tenant(conn, tenant)
    body = body.strip()
    if not body and not title:
        raise tenant_mod.ValidationError("an entry needs some text")
    cleaned = tenant_mod.validate_meta(record["fields"], meta or {})

    if title:
        headline = title.strip()
    else:
        # First sentence or line becomes the headline; the body keeps everything.
        headline = body.replace("\n", " ").split(". ")[0][:120].strip(" .") or body[:120]

    stamp = datetime.now().isoformat(timespec="seconds")
    cur = conn.execute(
        """INSERT INTO entries (tenant_id, day, at, title, body, minutes, meta, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (record["id"], day or db.today(), at or db.now_hm(), headline, body,
         minutes, json.dumps(cleaned), stamp, stamp),
    )
    return get_entry(conn, cur.lastrowid)


def get_entry(conn: sqlite3.Connection, entry_id: int) -> dict[str, Any]:
    row = conn.execute(f"{_ENTRY_SELECT} WHERE e.id = ?", (entry_id,)).fetchone()
    if row is None:
        raise NotFound(f"no entry {entry_id}")
    return db.row_to_entry(row)


def update_entry(conn: sqlite3.Connection, entry_id: int, **changes: Any) -> dict[str, Any]:
    current = get_entry(conn, entry_id)
    sets, values = [], []

    if changes.get("tenant"):
        record = get_tenant(conn, changes["tenant"])
        sets.append("tenant_id = ?")
        values.append(record["id"])
        # Moving tenants revalidates meta against the destination's schema.
        target_fields = record["fields"]
    else:
        target_fields = get_tenant(conn, current["tenant"])["fields"]

    if changes.get("meta") is not None:
        sets.append("meta = ?")
        values.append(json.dumps(tenant_mod.validate_meta(target_fields, changes["meta"])))
    elif changes.get("tenant"):
        sets.append("meta = ?")
        values.append(json.dumps(tenant_mod.validate_meta(target_fields, {})))

    for column in ("day", "at", "title", "body"):
        if changes.get(column) is not None:
            sets.append(f"{column} = ?")
            values.append(changes[column])
    if "minutes" in changes:
        sets.append("minutes = ?")
        values.append(changes["minutes"])

    if sets:
        sets.append("updated_at = ?")
        values.extend([datetime.now().isoformat(timespec="seconds"), entry_id])
        conn.execute(f"UPDATE entries SET {', '.join(sets)} WHERE id = ?", values)
    return get_entry(conn, entry_id)


def delete_entry(conn: sqlite3.Connection, entry_id: int) -> None:
    get_entry(conn, entry_id)
    conn.execute("DELETE FROM entries WHERE id = ?", (entry_id,))


def list_entries(
    conn: sqlite3.Connection,
    *,
    tenant: str | None = None,
    day: str | None = None,
    since: str | None = None,
    until: str | None = None,
    query: str | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    where, params = [], []
    if tenant:
        where.append("t.slug = ?")
        params.append(tenant)
    if day:
        where.append("e.day = ?")
        params.append(day)
    if since:
        where.append("e.day >= ?")
        params.append(since)
    if until:
        where.append("e.day <= ?")
        params.append(until)

    sql = _ENTRY_SELECT
    if query:
        sql += " JOIN entries_fts f ON f.rowid = e.id"
        where.append("entries_fts MATCH ?")
        params.append(query)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY e.day DESC, e.at DESC LIMIT ?"
    params.append(limit)
    return [db.row_to_entry(r) for r in conn.execute(sql, params)]


# --------------------------------------------------------------------------- #
# aggregates
# --------------------------------------------------------------------------- #


def day_pips(conn: sqlite3.Connection, since: str, until: str) -> dict[str, list[str]]:
    """Which tenants have entries on each day, for the week strip."""
    rows = conn.execute(
        """SELECT DISTINCT e.day, t.slug FROM entries e
           JOIN tenants t ON t.id = e.tenant_id
           WHERE e.day BETWEEN ? AND ? ORDER BY t.position""",
        (since, until),
    )
    out: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        out[row["day"]].append(row["slug"])
    return dict(out)


def stats(conn: sqlite3.Connection, tenant: str, *, day: str | None = None) -> dict[str, Any]:
    """Per-tenant summary: this day's totals, all-time breakdown, daily counts."""
    record = get_tenant(conn, tenant)
    target = day or db.today()

    today_rows = list_entries(conn, tenant=tenant, day=target)
    logged = sum(e["minutes"] or 0 for e in today_rows)

    group_key = tenant_mod.primary_key_for(record["slug"], record["fields"])
    breakdown: Counter[str] = Counter()
    counts: Counter[str] = Counter()
    for entry in list_entries(conn, tenant=tenant, limit=100000):
        counts[entry["day"]] += 1
        if group_key:
            bucket = str(entry["meta"].get(group_key) or "untagged")
            breakdown[bucket] += entry["minutes"] or 0

    # Streak: consecutive days with at least one entry, counting back from target.
    streak, cursor = 0, date.fromisoformat(target)
    while counts.get(cursor.isoformat()):
        streak += 1
        cursor -= timedelta(days=1)

    return {
        "tenant": record["slug"],
        "day": target,
        "entries": len(today_rows),
        "minutes": logged,
        "streak": streak,
        "group_key": group_key,
        "breakdown": [
            {"key": k, "minutes": v} for k, v in breakdown.most_common(8)
        ],
        "daily": [{"day": d, "count": c} for d, c in sorted(counts.items())][-30:],
        "total_entries": sum(counts.values()),
    }


def export_markdown(conn: sqlite3.Connection, *, tenant: str | None = None,
                    since: str | None = None, until: str | None = None) -> str:
    """Render entries as Markdown, newest day first, grouped by day."""
    rows = list_entries(conn, tenant=tenant, since=since, until=until, limit=100000)
    if not rows:
        return "_No entries._\n"

    scope = tenant or "all tenants"
    lines = [f"# Daybook: {scope}", ""]
    current_day = None
    for entry in rows:
        if entry["day"] != current_day:
            current_day = entry["day"]
            lines += [f"## {current_day}", ""]
        bits = [entry["at"]]
        if not tenant:
            bits.append(f"[{entry['tenant']}]")
        lines.append(f"### {' '.join(bits)} {entry['title']}")
        if entry["body"] and entry["body"] != entry["title"]:
            lines += ["", entry["body"]]
        facts = [f"{k}: {v}" for k, v in entry["meta"].items()]
        if entry["minutes"]:
            facts.append(f"minutes: {entry['minutes']}")
        if facts:
            lines += ["", f"*{' | '.join(facts)}*"]
        lines.append("")
    return "\n".join(lines)


def field_values(conn: sqlite3.Connection, tenant: str) -> dict[str, list[str]]:
    """Values already used for each of a tenant's fields.

    Feeds the composer's autocomplete so open fields (project, topic) suggest
    what you have used before without refusing anything new.
    """
    record = get_tenant(conn, tenant)
    seen: dict[str, Counter[str]] = {f["key"]: Counter() for f in record["fields"]}
    rows = conn.execute(
        "SELECT meta FROM entries WHERE tenant_id = ?", (record["id"],)
    )
    for row in rows:
        for key, value in json.loads(row["meta"]).items():
            if key in seen and isinstance(value, str) and value:
                seen[key][value] += 1
    return {key: [v for v, _ in counter.most_common(50)] for key, counter in seen.items()}
