"""HTTP API and static hosting for the web UI.

Binds to loopback by default. There is no authentication and none is planned:
this is a single-user diary on your own machine, and adding a login would be
security theatre over a file you already own. Do not expose the port.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, PlainTextResponse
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


def create_app() -> FastAPI:
    db.init()
    app = FastAPI(title="Daybook", docs_url="/api/docs", openapi_url="/api/openapi.json")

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

    return app


app = create_app()
