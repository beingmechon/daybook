"""MCP server: lets any AI client (Claude, Kiro, VS Code, Cursor, ...) use Daybook.

Two transports share this code:

- ``day mcp`` runs it over stdio. AI clients start that command themselves.
- ``day serve`` mounts it at ``/mcp`` (Streamable HTTP) behind the API token.

How the stdio server reaches the diary, checked on every call:

1. A running Daybook (``day serve``) answers on its port: forward the call to
   its API with the local token. The diary stays open in one process only.
2. The diary is not encrypted: open the SQLite file directly.
3. The diary is encrypted: unlock with the OS keyring (``day keyring``) or
   Touch ID (``day touchid``), keep it open while calls arrive, and close it
   after IDLE_SECONDS so ``day serve`` or the app can open it again.
4. Otherwise: return a tool error that says how to unlock. The server never
   asks for the password, and never takes it as a tool argument.

Privacy: an AI client sends what it reads to its model provider. Only the
tenants in ``mcp.json`` (default: work) are visible. Change them with
``day mcp share``.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import date, timedelta
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from . import __version__, config, db, store
from .tenants import ValidationError

IDLE_SECONDS = 90
DEFAULT_SHARED = ["work"]

INSTRUCTIONS = """Daybook is the user's local diary and work log, split into tenants
(for example work, personal, health, learning). Each tenant has its own fields.

- Call daybook_list_tenants first to learn the tenants you may use and their fields.
- Log what the user did with daybook_add_entry. Keep the first sentence short:
  it becomes the title. Put the details after it. Fill fields such as project
  and status when you know them. Dates are YYYY-MM-DD and times are HH:MM, in
  the user's local time.
- Read with daybook_get_entries (a day or a date range) or daybook_search_entries.
- Never delete or rewrite entries unless the user asked for that change.
"""


# --------------------------------------------------------------------------- models


class FieldSpec(BaseModel):
    key: str
    type: str = Field(description="text, number or select")
    options: list[str] = Field(default_factory=list, description="Allowed values for a select field; empty means any.")
    required: bool = False


class Tenant(BaseModel):
    slug: str
    name: str
    prompt: str = Field(description="What this tenant is for.")
    fields: list[FieldSpec]


class Entry(BaseModel):
    id: int
    tenant: str
    day: str = Field(description="YYYY-MM-DD")
    at: str = Field(description="HH:MM")
    title: str
    body: str
    minutes: int | None = None
    fields: dict[str, Any] = Field(default_factory=dict)


class Deleted(BaseModel):
    deleted: int


def _entry(raw: dict[str, Any]) -> Entry:
    return Entry(
        id=raw["id"], tenant=raw["tenant"], day=raw["day"], at=raw["at"],
        title=raw["title"], body=raw["body"], minutes=raw.get("minutes"),
        fields=raw.get("meta") or {},
    )


def _tenant(raw: dict[str, Any]) -> Tenant:
    return Tenant(
        slug=raw["slug"], name=raw["name"], prompt=raw.get("prompt", ""),
        fields=[FieldSpec(key=f["key"], type=f.get("type", "text"),
                          options=f.get("options") or [], required=bool(f.get("required")))
                for f in raw.get("fields", [])],
    )


# --------------------------------------------------------------------------- sharing


def settings_path():
    return config.data_dir() / "mcp.json"


def shared_tenants() -> list[str] | None:
    """Tenant slugs AI clients may see. None means every tenant."""
    try:
        data = json.loads(settings_path().read_text())
    except (OSError, ValueError):
        return list(DEFAULT_SHARED)
    shared = data.get("tenants", DEFAULT_SHARED)
    return None if shared == "all" else list(shared)


def set_shared_tenants(slugs: list[str] | None) -> None:
    settings_path().write_text(json.dumps({"tenants": "all" if slugs is None else slugs}, indent=2))


def _check_shared(slug: str) -> None:
    shared = shared_tenants()
    if shared is not None and slug not in shared:
        raise ToolError(
            f"tenant '{slug}' is not shared with AI clients. Shared: {', '.join(shared) or 'none'}. "
            f"The user can share it with: day mcp share {slug}"
        )


# --------------------------------------------------------------------------- backends


class Locked(ToolError):
    pass


LOCKED_HELP = (
    "Daybook is encrypted and locked. Ask the user to do one of these, then try again: "
    "(1) run `day serve` and unlock it; or (2) run `day keyring` once, so AI clients can "
    "unlock it while the user is logged in; or (3) on a Mac, run `day touchid`."
)


class ApiBackend:
    """Forward calls to a running ``day serve``."""

    def __init__(self, base: str, token: str):
        self.base, self.token = base, token

    def _call(self, method: str, path: str, payload: Any = None, query: dict | None = None):
        if query:
            path += "?" + urllib.parse.urlencode({k: v for k, v in query.items() if v is not None})
        req = urllib.request.Request(
            self.base + path, method=method,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.token}"},
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as res:
                body = res.read()
                return json.loads(body) if body else None
        except urllib.error.HTTPError as exc:
            try:
                detail = json.loads(exc.read()).get("detail", exc.reason)
            except Exception:  # noqa: BLE001
                detail = exc.reason
            raise ToolError(str(detail)) from None

    def tenants(self):
        return self._call("GET", "/api/tenants")

    def entries(self, **q):
        q["q"] = q.pop("query", None)
        return self._call("GET", "/api/entries", query=q)

    def get(self, entry_id):
        return self._call("GET", f"/api/entries/{entry_id}")

    def add(self, **payload):
        return self._call("POST", "/api/entries", payload)

    def update(self, entry_id, **payload):
        return self._call("PATCH", f"/api/entries/{entry_id}", payload)

    def delete(self, entry_id):
        self._call("DELETE", f"/api/entries/{entry_id}")

    def stats(self, tenant, day):
        return self._call("GET", "/api/stats", query={"tenant": tenant, "day": day})


class DirectBackend:
    """Use the store in this process: inside ``day serve``, or a diary we opened."""

    def __init__(self):
        self._lock = threading.RLock()
        self._session = None
        self._last_use = 0.0
        self._timer: threading.Timer | None = None

    @contextmanager
    def conn(self, *, own: bool):
        """A connection. With own=True this process opens the diary itself."""
        with self._lock:
            if own:
                self._ensure_open()
            try:
                with db.session() as connection:
                    yield connection
            except store.NotFound as exc:
                raise ToolError(str(exc)) from None
            except (ValidationError, ValueError) as exc:
                raise ToolError(str(exc)) from None
            finally:
                if own:
                    self._last_use = time.monotonic()
                    self._schedule_close()

    def _ensure_open(self) -> None:
        from . import unlock

        if db.is_encrypted():
            return
        if not unlock.is_encrypted_diary():
            db.init()
            return
        try:
            session = unlock.unattended()
        except Exception as exc:  # noqa: BLE001 - e.g. another process holds the lock
            raise Locked(f"{LOCKED_HELP} ({exc})") from None
        if session is None:
            raise Locked(LOCKED_HELP)
        self._session = session

    def _schedule_close(self) -> None:
        if self._session is None:
            return
        if self._timer:
            self._timer.cancel()
        self._timer = threading.Timer(IDLE_SECONDS, self._close_if_idle)
        self._timer.daemon = True
        self._timer.start()

    def _close_if_idle(self) -> None:
        with self._lock:
            if self._session and time.monotonic() - self._last_use >= IDLE_SECONDS - 1:
                self._session.close()
                self._session = None

    def close(self) -> None:
        with self._lock:
            if self._timer:
                self._timer.cancel()
            if self._session:
                self._session.close()
                self._session = None


class Gateway:
    """Pick a backend per call (see the module docstring)."""

    def __init__(self, local: bool):
        self.local = local
        self.direct = DirectBackend()

    def _running_server(self) -> ApiBackend | None:
        token = config.api_token(create=False)
        if not token:
            return None
        base = f"http://{config.DEFAULT_HOST}:{config.DEFAULT_PORT}"
        # Probe an authenticated route: an answer on the port is not enough,
        # it must be this diary's server and accept this diary's token.
        req = urllib.request.Request(base + "/api/tenants", headers={"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(req, timeout=0.5) as res:
                if res.status == 200:
                    return ApiBackend(base, token)
        except (OSError, ValueError):
            return None
        return None

    def run(self, api_call, direct_call):
        if not self.local and self.direct._session is None:
            api = self._running_server()
            if api is not None:
                return api_call(api)
        with self.direct.conn(own=not self.local) as connection:
            return direct_call(connection)


# --------------------------------------------------------------------------- server

RO = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
ADD = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
EDIT = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False)


def _today() -> str:
    return date.today().isoformat()


def build_server(local: bool = False) -> MCPServer:
    """Build the server. local=True means it runs inside ``day serve``."""
    gw = Gateway(local)
    server = MCPServer(
        "daybook",
        title="Daybook",
        description="Local-first diary and work log",
        instructions=INSTRUCTIONS,
        website_url="https://github.com/beingmechon/daybook",
        version=__version__,
        log_level="WARNING",
    )

    def visible(entries: list[dict]) -> list[Entry]:
        shared = shared_tenants()
        return [_entry(e) for e in entries if shared is None or e["tenant"] in shared]

    def fetch(entry_id: int) -> dict:
        raw = gw.run(lambda api: api.get(entry_id), lambda c: store.get_entry(c, entry_id))
        _check_shared(raw["tenant"])
        return raw

    @server.tool(name="daybook_list_tenants", title="List tenants", annotations=RO)
    def list_tenants() -> list[Tenant]:
        """List the tenants (diaries) you may read and write, with their fields.

        Call this first. Use a tenant's slug in the other tools, and only the
        field keys and select options it lists.
        """
        shared = shared_tenants()
        rows = gw.run(lambda api: api.tenants(), lambda c: store.list_tenants(c))
        return [_tenant(t) for t in rows if shared is None or t["slug"] in shared]

    @server.tool(name="daybook_add_entry", title="Log an entry", annotations=ADD)
    def add_entry(
        text: str,
        tenant: str = "work",
        title: str | None = None,
        day: str | None = None,
        at: str | None = None,
        minutes: int | None = None,
        fields: dict[str, Any] | None = None,
    ) -> Entry:
        """Log one entry: something the user did, decided, learned or noticed.

        Args:
            text: What happened. The first sentence becomes the title unless
                title is set. Put details after it.
            tenant: Tenant slug from daybook_list_tenants. Default: work.
            title: Optional short title that overrides the first sentence.
            day: YYYY-MM-DD. Default: today.
            at: HH:MM, 24-hour local time. Default: now.
            minutes: Time spent, if known.
            fields: Tenant fields, for example {"project": "api", "status": "done"}.
        """
        _check_shared(tenant)
        payload = {"tenant": tenant, "body": text, "title": title, "day": day, "at": at,
                   "minutes": minutes, "meta": fields or {}}
        raw = gw.run(lambda api: api.add(**payload),
                     lambda c: store.add_entry(c, **{**payload, "meta": payload["meta"]}))
        return _entry(raw)

    @server.tool(name="daybook_get_entries", title="Get entries by date", annotations=RO)
    def get_entries(
        day: str | None = None,
        since: str | None = None,
        until: str | None = None,
        tenant: str | None = None,
        limit: int = 200,
    ) -> list[Entry]:
        """Get entries for one day or a date range, newest first.

        Args:
            day: One day, YYYY-MM-DD. If day, since and until are all empty, today.
            since: Range start, YYYY-MM-DD, inclusive.
            until: Range end, YYYY-MM-DD, inclusive.
            tenant: Only this tenant. Default: every shared tenant.
            limit: Maximum entries to return (1-1000).
        """
        if tenant:
            _check_shared(tenant)
        if not (day or since or until):
            day = _today()
        q = {"tenant": tenant, "day": day, "since": since, "until": until, "limit": max(1, min(limit, 1000))}
        rows = gw.run(lambda api: api.entries(**q), lambda c: store.list_entries(c, **q))
        return visible(rows)

    @server.tool(name="daybook_search_entries", title="Search entries", annotations=RO)
    def search_entries(query: str, tenant: str | None = None, limit: int = 50) -> list[Entry]:
        """Full-text search over titles and bodies, across all dates.

        Args:
            query: Words to find. Supports SQLite FTS5 syntax, for example
                "deploy AND staging" or "migrat*".
            tenant: Only this tenant. Default: every shared tenant.
            limit: Maximum entries to return (1-500).
        """
        if tenant:
            _check_shared(tenant)
        q = {"tenant": tenant, "query": query, "limit": max(1, min(limit, 500))}
        rows = gw.run(lambda api: api.entries(**q), lambda c: store.list_entries(c, **q))
        return visible(rows)

    @server.tool(name="daybook_update_entry", title="Edit an entry", annotations=EDIT)
    def update_entry(
        entry_id: int,
        text: str | None = None,
        title: str | None = None,
        day: str | None = None,
        at: str | None = None,
        minutes: int | None = None,
        fields: dict[str, Any] | None = None,
    ) -> Entry:
        """Change an existing entry. Only the arguments you pass change.

        Use this only when the user asks to correct or extend an entry.
        fields replaces all tenant fields of the entry.
        """
        fetch(entry_id)
        changes = {k: v for k, v in {"body": text, "title": title, "day": day, "at": at,
                                     "minutes": minutes, "meta": fields}.items() if v is not None}
        if not changes:
            raise ToolError("nothing to change: pass at least one of text, title, day, at, minutes, fields")
        raw = gw.run(lambda api: api.update(entry_id, **changes),
                     lambda c: store.update_entry(c, entry_id, **changes))
        return _entry(raw)

    @server.tool(name="daybook_delete_entry", title="Delete an entry",
                 annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True,
                                             idempotent_hint=True, open_world_hint=False))
    def delete_entry(entry_id: int, confirm: bool = False) -> Deleted:
        """Delete one entry permanently. This cannot be undone.

        Only call this when the user explicitly asked to delete this entry.
        Show the user the entry first, then call again with confirm=true.
        """
        raw = fetch(entry_id)
        if not confirm:
            raise ToolError(
                f"not deleted. Entry #{entry_id} is '{raw['title']}' on {raw['day']}. "
                "Confirm with the user, then call again with confirm=true."
            )
        gw.run(lambda api: api.delete(entry_id), lambda c: store.delete_entry(c, entry_id))
        return Deleted(deleted=entry_id)

    @server.tool(name="daybook_stats", title="Tenant summary", annotations=RO)
    def stats(tenant: str = "work", day: str | None = None) -> dict[str, Any]:
        """Summary of a tenant: entries and minutes on a day, all-time totals,
        the breakdown by its main field (for example project), and the streak.
        """
        _check_shared(tenant)
        return gw.run(lambda api: api.stats(tenant, day), lambda c: store.stats(c, tenant, day=day))

    # ------------------------------------------------------------- resources

    def _day_markdown(d: str) -> str:
        entries = get_entries(day=d)
        if not entries:
            return f"# {d}\n\nNothing logged."
        lines = [f"# {d}"]
        for e in sorted(entries, key=lambda x: (x.tenant, x.at)):
            extra = ", ".join(f"{k}: {v}" for k, v in e.fields.items())
            lines.append(f"\n## {e.at} [{e.tenant}] {e.title}  (#{e.id})\n\n{e.body}"
                         + (f"\n\n_{extra}_" if extra else ""))
        return "\n".join(lines)

    @server.resource("daybook://today", name="today", title="Today's entries", mime_type="text/markdown")
    def today_resource() -> str:
        """Every shared entry logged today, as Markdown."""
        return _day_markdown(_today())

    @server.resource("daybook://day/{day}", name="day", title="Entries for a day", mime_type="text/markdown")
    def day_resource(day: str) -> str:
        """Every shared entry on one day (YYYY-MM-DD), as Markdown."""
        return _day_markdown(day)

    # --------------------------------------------------------------- prompts

    @server.prompt(name="standup", title="Daily standup")
    def standup(tenant: str = "work") -> str:
        """Write a standup from yesterday's and today's entries."""
        y = (date.today() - timedelta(days=1)).isoformat()
        return (f"Use daybook_get_entries with tenant='{tenant}' for {y} and for {_today()}. "
                "Write a short standup with three headings: Yesterday, Today, Blockers. "
                "Use bullet points, name projects, and do not invent work that is not in the entries.")

    @server.prompt(name="weekly_review", title="Weekly review")
    def weekly_review(tenant: str = "work") -> str:
        """Summarise the last 7 days."""
        since = (date.today() - timedelta(days=6)).isoformat()
        return (f"Use daybook_get_entries with tenant='{tenant}', since='{since}', until='{_today()}'. "
                "Write a weekly review: main outcomes per project, what shipped, what is still open, "
                "and patterns worth noting. Cite entry dates.")

    @server.prompt(name="log_my_work", title="Log what we just did")
    def log_my_work(tenant: str = "work") -> str:
        """Log the work done in this conversation."""
        return ("Look back over this conversation and list the concrete work we finished. "
                f"Call daybook_list_tenants, then log one entry per piece of work in tenant '{tenant}' "
                "with daybook_add_entry. Start each entry with a short title sentence, then details. "
                "Set the project field when you can tell it. Then show the user what you logged.")

    server._daybook_gateway = gw  # for tests and clean shutdown
    return server


def run_stdio() -> None:
    server = build_server(local=False)
    try:
        server.run("stdio")
    finally:
        server._daybook_gateway.direct.close()


if __name__ == "__main__":  # pragma: no cover
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    run_stdio()
