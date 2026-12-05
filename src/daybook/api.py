"""HTTP API, MCP endpoint and static hosting for the web UI.

Binds to loopback. Three checks guard every request:

1. Host must be a loopback name. This stops DNS rebinding, where a web page
   points its own domain at 127.0.0.1 to read the API.
2. Origin, when a browser sends one, must be this server. This stops other
   web pages from calling the API with your cookie.
3. /api and /mcp need the token from ``config.api_token()``, as
   ``Authorization: Bearer <token>`` or as the ``daybook_token`` cookie. The
   web UI gets the cookie from a link that carries ``?token=``, which
   ``day serve`` prints. Other users on the machine cannot read the token.

Do not expose the port beyond loopback.
"""

from __future__ import annotations

from typing import Any

import hmac
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, db, store
from .tenants import ValidationError


class EntryIn(BaseModel):
    tenant: str
    body: str
    title: str | None = None
    day: str | None = None
    at: str | None = None
    minutes: int | None = None
    meta: dict[str, Any] = Field(default_factory=dict)


class EntryPatch(BaseModel):
    tenant: str | None = None
    body: str | None = None
    title: str | None = None
    day: str | None = None
    at: str | None = None
    minutes: int | None = None
    meta: dict[str, Any] | None = None


class TenantIn(BaseModel):
    slug: str
    name: str
    color: str = "#2F5FD8"
    prompt: str = ""
    fields: list[dict[str, Any]] = Field(default_factory=list)


class TenantPatch(BaseModel):
    name: str | None = None
    color: str | None = None
    prompt: str | None = None
    position: int | None = None
    archived: bool | None = None
    fields: list[dict[str, Any]] | None = None


LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}
COOKIE = "daybook_token"
OPEN_PATHS = {"/api/docs", "/api/openapi.json", "/favicon.ico", "/healthz"}

LOCKED_PAGE = """<!doctype html><meta charset="utf-8"><title>Daybook</title>
<body style="font:16px system-ui;background:#14171c;color:#e8e8e8;display:grid;place-items:center;height:90vh">
<div style="max-width:32rem"><h1>Daybook</h1>
<p>Open the link that <code>day serve</code> printed. It carries a token, so
only you can open this diary.</p>
<p>Run <code>day serve --print-url</code> to see the link again.</p></div>"""


def _hostname(value: str) -> str:
    return urlsplit("//" + value).hostname or ""


def _auth_middleware(app: FastAPI, token: str) -> None:
    @app.middleware("http")
    async def guard(request: Request, call_next):
        host = request.headers.get("host", "")
        if _hostname(host) not in LOOPBACK_HOSTS:
            return JSONResponse({"detail": "Host not allowed"}, status_code=421)
        origin = request.headers.get("origin")
        if origin and origin != "null" and urlsplit(origin).netloc != host:
            return JSONResponse({"detail": "Origin not allowed"}, status_code=403)

        path = request.url.path
        if path == "/" and request.query_params.get("token"):
            if hmac.compare_digest(request.query_params["token"], token):
                response = RedirectResponse("/", status_code=303)
                response.set_cookie(COOKIE, token, httponly=True, samesite="strict", path="/")
                return response
            return HTMLResponse(LOCKED_PAGE, status_code=401)

        protected = path.startswith("/api/") or path == "/mcp" or path.startswith("/mcp/") or path == "/"
        if protected and path not in OPEN_PATHS:
            supplied = request.cookies.get(COOKIE, "")
            header = request.headers.get("authorization", "")
            if header.lower().startswith("bearer "):
                supplied = header[7:].strip()
            if not (supplied and hmac.compare_digest(supplied, token)):
                if path == "/":
                    return HTMLResponse(LOCKED_PAGE, status_code=401)
                return JSONResponse(
                    {"detail": "missing or wrong token; see `day serve --print-url`"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )
        return await call_next(request)


def create_app(token: str | None = None, *, mcp: bool = True) -> FastAPI:
    db.init()
    token = token or config.api_token()
    mcp_server = None
    lifespan = None
    if mcp:
        from contextlib import asynccontextmanager

        from .mcp_server import build_server

        mcp_server = build_server(local=True)
        mcp_http = mcp_server.streamable_http_app(streamable_http_path="/mcp", stateless_http=True)

        @asynccontextmanager
        async def lifespan(_app):
            async with mcp_server.session_manager.run():
                yield

    app = FastAPI(title="Daybook", docs_url="/api/docs", openapi_url="/api/openapi.json", lifespan=lifespan)
    _auth_middleware(app, token)

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "encrypted": db.is_encrypted()}

    def fail(exc: Exception, status: int = 400):
        return HTTPException(status_code=status, detail=str(exc))

    # ----------------------------------------------------------------- tenants
    @app.get("/api/tenants")
    def get_tenants(include_archived: bool = False):
        with db.session() as conn:
            return store.list_tenants(conn, include_archived=include_archived)

    @app.post("/api/tenants", status_code=201)
    def post_tenant(payload: TenantIn):
        with db.session() as conn:
            try:
                return store.create_tenant(conn, **payload.model_dump())
            except ValidationError as exc:
                raise fail(exc) from exc

    @app.patch("/api/tenants/{slug}")
    def patch_tenant(slug: str, payload: TenantPatch):
        with db.session() as conn:
            try:
                return store.update_tenant(conn, slug, **payload.model_dump(exclude_unset=True))
            except store.NotFound as exc:
                raise fail(exc, 404) from exc
            except ValidationError as exc:
                raise fail(exc) from exc

    @app.delete("/api/tenants/{slug}")
    def remove_tenant(slug: str):
        with db.session() as conn:
            try:
                return {"deleted_entries": store.delete_tenant(conn, slug)}
            except store.NotFound as exc:
                raise fail(exc, 404) from exc

    # ----------------------------------------------------------------- entries
    @app.get("/api/entries")
    def get_entries(
        tenant: str | None = None,
        day: str | None = None,
        since: str | None = None,
        until: str | None = None,
        q: str | None = None,
        limit: int = Query(500, le=5000),
    ):
        with db.session() as conn:
            return store.list_entries(
                conn, tenant=tenant, day=day, since=since, until=until, query=q, limit=limit
            )

    @app.post("/api/entries", status_code=201)
    def post_entry(payload: EntryIn):
        with db.session() as conn:
            try:
                return store.add_entry(conn, **payload.model_dump())
            except store.NotFound as exc:
                raise fail(exc, 404) from exc
            except ValidationError as exc:
                raise fail(exc) from exc

    @app.get("/api/entries/{entry_id}")
    def get_entry(entry_id: int):
        with db.session() as conn:
            try:
                return store.get_entry(conn, entry_id)
            except store.NotFound as exc:
                raise fail(exc, 404) from exc

    @app.patch("/api/entries/{entry_id}")
    def patch_entry(entry_id: int, payload: EntryPatch):
        with db.session() as conn:
            try:
                return store.update_entry(conn, entry_id, **payload.model_dump(exclude_unset=True))
            except store.NotFound as exc:
                raise fail(exc, 404) from exc
            except ValidationError as exc:
                raise fail(exc) from exc

    @app.delete("/api/entries/{entry_id}", status_code=204)
    def remove_entry(entry_id: int):
        with db.session() as conn:
            try:
                store.delete_entry(conn, entry_id)
            except store.NotFound as exc:
                raise fail(exc, 404) from exc

    # -------------------------------------------------------------- aggregates
    @app.get("/api/stats")
    def get_stats(tenant: str, day: str | None = None):
        with db.session() as conn:
            try:
                return store.stats(conn, tenant, day=day)
            except store.NotFound as exc:
                raise fail(exc, 404) from exc

    @app.get("/api/values")
    def get_values(tenant: str):
        """Past values per field, for composer autocomplete."""
        with db.session() as conn:
            try:
                return store.field_values(conn, tenant)
            except store.NotFound as exc:
                raise fail(exc, 404) from exc

    @app.get("/api/days")
    def get_days(since: str, until: str):
        with db.session() as conn:
            return store.day_pips(conn, since, until)

    @app.get("/api/export", response_class=PlainTextResponse)
    def get_export(tenant: str | None = None, since: str | None = None, until: str | None = None):
        with db.session() as conn:
            return store.export_markdown(conn, tenant=tenant, since=since, until=until)

    # ------------------------------------------------------------------ static
    web = config.web_dir()
    if web.exists():
        app.mount("/static", StaticFiles(directory=web), name="static")

        @app.get("/")
        def index():
            return FileResponse(web / "index.html")

    if mcp_server is not None:
        # Mounted last so the API and UI routes win. The auth guard above
        # already applies to /mcp.
        app.mount("/", mcp_http)

    return app
