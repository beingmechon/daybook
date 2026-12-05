"""The ``day`` command: capture and review the diary from a terminal."""

from __future__ import annotations

import atexit
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.table import Table

from . import clipboard, config, db, store, unlock as unlock_mod
from .tenants import ValidationError

cli = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Daybook: a tenant-scoped diary for day-to-day activity.",
)
tenant_cli = typer.Typer(no_args_is_help=True, help="Inspect and manage tenants.")
cli.add_typer(tenant_cli, name="tenant")
mcp_cli = typer.Typer(help="Connect AI clients (Claude, Kiro, VS Code, Cursor, ...) over MCP.")
cli.add_typer(mcp_cli, name="mcp")

out = Console()
err = Console(stderr=True)


def _open_diary() -> None:
    """Make the diary readable, unlocking it first when it is encrypted.

    An unencrypted diary (no vault yet) keeps working exactly as before, so
    nothing breaks for anyone who has not turned encryption on.
    """
    if db.is_encrypted():
        return
    if not unlock_mod.crypto.Vault.exists(unlock_mod.vault_path()):
        db.init()
        return

    session = None
    from . import keystore

    if keystore.is_enrolled():
        try:
            session = unlock_mod.with_keyring()
        except (LookupError, unlock_mod.crypto.BadPassword):
            session = None
    if session is None and keychain_ready():
        try:
            session = unlock_mod.with_touch_id("unlock your Daybook")
        except (PermissionError, LookupError):
            session = None
        except Exception as exc:  # noqa: BLE001 - fall through to the password
            err.print(f"[dim]Touch ID unavailable: {exc}[/]")
            session = None

    while session is None:
        password = typer.prompt("Password", hide_input=True)
        try:
            session = unlock_mod.with_password(password)
        except unlock_mod.crypto.BadPassword:
            err.print("[red]Wrong password.[/]")
        except Exception as exc:  # noqa: BLE001
            _die(str(exc))

    atexit.register(session.close)


def _report_tier(tier: str) -> None:
    """Say plainly how well Touch ID is actually protected."""
    from . import keychain

    if tier == keychain.ENFORCED:
        out.print("[green]Touch ID enabled.[/] [dim]The keychain enforces the "
                  "fingerprint check.[/]")
    else:
        out.print("[green]Touch ID enabled.[/] [yellow]Convenience tier.[/]")
        out.print("[dim]Without a paid Apple Developer ID the key sits in your "
                  "login keychain, so code running as you on an unlocked Mac "
                  "could read it without the prompt. Your password and the "
                  "encrypted file are unaffected.[/]")


def keychain_ready() -> bool:
    from . import keychain

    return keychain.availability().usable and keychain.is_enrolled()




def _die(message: str) -> None:
    err.print(f"[bold red]error[/] {message}")
    raise typer.Exit(1)


def _parse_pairs(pairs: list[str] | None) -> dict[str, Any]:
    """Turn ``--set project=courtroom`` repetitions into a dict."""
    meta: dict[str, Any] = {}
    for pair in pairs or []:
        if "=" not in pair:
            _die(f"--set expects key=value, got '{pair}'")
        key, value = pair.split("=", 1)
        meta[key.strip()] = value.strip()
    return meta


def _print_entries(entries: list[dict[str, Any]], *, show_tenant: bool) -> None:
    if not entries:
        out.print("[dim]Nothing logged.[/]")
        return
    current_day = None
    for entry in entries:
        if entry["day"] != current_day:
            current_day = entry["day"]
            heading = date.fromisoformat(current_day).strftime("%a %d %b %Y")
            out.print(f"\n[bold]{heading}[/]  [dim]{current_day}[/]")
        prefix = f"[dim]{entry['at']}[/]  "
        if show_tenant:
            prefix += f"[bold]{entry['tenant']}[/]  "
        out.print(f"  {prefix}{entry['title']}  [dim]#{entry['id']}[/]")
        facts = [f"{k}={v}" for k, v in entry["meta"].items()]
        if entry["minutes"]:
            facts.append(f"{entry['minutes']}m")
        if facts:
            out.print(f"        [dim]{'  '.join(facts)}[/]")


@cli.command()
def log(
    text: Annotated[str, typer.Argument(help="What happened. First sentence becomes the title.")],
    tenant: Annotated[str, typer.Option("--tenant", "-t", help="Tenant slug, e.g. work.")] = "work",
    minutes: Annotated[int | None, typer.Option("--minutes", "-m", help="Time spent.")] = None,
    day: Annotated[str | None, typer.Option("--day", "-d", help="YYYY-MM-DD. Defaults to today.")] = None,
    at: Annotated[str | None, typer.Option("--at", help="HH:MM. Defaults to now.")] = None,
    title: Annotated[str | None, typer.Option("--title", help="Override the derived title.")] = None,
    set_: Annotated[list[str] | None, typer.Option("--set", "-s",
        help="Tenant field, repeatable: --set project=courtroom")] = None,
) -> None:
    """Log an entry to a tenant."""
    _open_diary()
    with db.session() as conn:
        try:
            entry = store.add_entry(
                conn, tenant=tenant, body=text, title=title, day=day, at=at,
                minutes=minutes, meta=_parse_pairs(set_),
            )
        except (store.NotFound, ValidationError) as exc:
            _die(str(exc))
    out.print(f"[green]logged[/] [bold]{entry['tenant']}[/] #{entry['id']}  {entry['title']}")


@cli.command()
def today(
    tenant: Annotated[str | None, typer.Option("--tenant", "-t")] = None,
) -> None:
    """Show today's entries."""
    _open_diary()
    with db.session() as conn:
        entries = store.list_entries(conn, tenant=tenant, day=db.today())
    _print_entries(list(reversed(entries)), show_tenant=tenant is None)


@cli.command()
def week(
    tenant: Annotated[str | None, typer.Option("--tenant", "-t")] = None,
    days: Annotated[int, typer.Option("--days", "-n", help="How far back to look.")] = 7,
) -> None:
    """Show the last N days."""
    _open_diary()
    since = (date.today() - timedelta(days=days - 1)).isoformat()
    with db.session() as conn:
        entries = store.list_entries(conn, tenant=tenant, since=since)
    _print_entries(entries, show_tenant=tenant is None)


@cli.command()
def search(
    query: Annotated[str, typer.Argument(help="Full-text query over titles and bodies.")],
    tenant: Annotated[str | None, typer.Option("--tenant", "-t")] = None,
) -> None:
    """Search entries."""
    _open_diary()
    with db.session() as conn:
        entries = store.list_entries(conn, tenant=tenant, query=query)
    _print_entries(entries, show_tenant=tenant is None)


@cli.command()
def stats(
    tenant: Annotated[str, typer.Option("--tenant", "-t")] = "work",
    day: Annotated[str | None, typer.Option("--day", "-d")] = None,
) -> None:
    """Show a tenant's summary."""
    _open_diary()
    with db.session() as conn:
        try:
            summary = store.stats(conn, tenant, day=day)
        except store.NotFound as exc:
            _die(str(exc))

    hours, mins = divmod(summary["minutes"], 60)
    logged = f"{hours}h {mins}m" if hours else f"{mins}m"
    out.print(f"\n[bold]{tenant}[/]  [dim]{summary['day']}[/]")
    out.print(f"  entries today   {summary['entries']}")
    out.print(f"  logged today    {logged}")
    out.print(f"  day streak      {summary['streak']}")
    out.print(f"  entries total   {summary['total_entries']}")
    if summary["breakdown"]:
        table = Table(title=f"\nby {summary['group_key']}", title_justify="left", box=None)
        table.add_column(summary["group_key"] or "key")
        table.add_column("minutes", justify="right")
        for row in summary["breakdown"]:
            table.add_row(row["key"], str(row["minutes"]))
        out.print(table)


@cli.command()
def export(
    tenant: Annotated[str | None, typer.Option("--tenant", "-t")] = None,
    since: Annotated[str | None, typer.Option("--since")] = None,
    until: Annotated[str | None, typer.Option("--until")] = None,
) -> None:
    """Write entries to stdout as Markdown."""
    _open_diary()
    with db.session() as conn:
        typer.echo(store.export_markdown(conn, tenant=tenant, since=since, until=until))


@cli.command()
def rm(entry_id: Annotated[int, typer.Argument(help="Entry id, shown as #N.")]) -> None:
    """Delete an entry."""
    _open_diary()
    with db.session() as conn:
        try:
            entry = store.get_entry(conn, entry_id)
        except store.NotFound as exc:
            _die(str(exc))
        typer.confirm(f"Delete #{entry_id} ({entry['title']})?", abort=True)
        store.delete_entry(conn, entry_id)
    out.print(f"[green]deleted[/] #{entry_id}")


@cli.command()
def serve(
    host: Annotated[str, typer.Option("--host")] = config.DEFAULT_HOST,
    port: Annotated[int, typer.Option("--port", "-p")] = config.DEFAULT_PORT,
    reload: Annotated[bool, typer.Option("--reload", help="Restart on code changes (plaintext diary only).")] = False,
    print_url: Annotated[bool, typer.Option("--print-url", help="Print the sign-in link and exit.")] = False,
    open_browser: Annotated[bool, typer.Option("--open", help="Open the web UI in your browser.")] = False,
) -> None:
    """Serve the web UI, the JSON API and the MCP endpoint (/mcp)."""
    token = config.api_token()
    url = f"http://{host}:{port}/?token={token}"
    if print_url:
        out.print(url)
        return
    import uvicorn

    _open_diary()
    out.print(f"[bold]Daybook[/] http://{host}:{port}   [dim]data {config.data_dir()}[/]")
    out.print(f"  web UI  {url}")
    out.print(f"  MCP     http://{host}:{port}/mcp  [dim](Authorization: Bearer <token in {config.token_path()}>)[/]")
    if open_browser:
        import webbrowser

        webbrowser.open(url)
    uvicorn.run("daybook.api:create_app", factory=True, host=host, port=port, reload=reload, log_level="warning")


@tenant_cli.command("list")
def tenant_list() -> None:
    """List tenants and their fields."""
    _open_diary()
    with db.session() as conn:
        rows = store.list_tenants(conn, include_archived=True)
    table = Table(box=None)
    table.add_column("slug", style="bold")
    table.add_column("name")
    table.add_column("fields")
    table.add_column("", style="dim")
    for tenant in rows:
        fields = ", ".join(
            f"{f['key']}" + (f"({'|'.join(f['options'])})" if f["options"] else "")
            for f in tenant["fields"]
        )
        table.add_row(tenant["slug"], tenant["name"], fields or "-",
                      "archived" if tenant["archived"] else "")
    out.print(table)


@tenant_cli.command("add")
def tenant_add(
    slug: Annotated[str, typer.Argument(help="Short lowercase id, e.g. side-project.")],
    name: Annotated[str | None, typer.Option("--name")] = None,
    color: Annotated[str, typer.Option("--color", help="Hex, e.g. #2F5FD8.")] = "#2F5FD8",
    prompt: Annotated[str, typer.Option("--prompt", help="Composer placeholder.")] = "",
    field: Annotated[list[str] | None, typer.Option("--field", "-f",
        help="Repeatable. key:type or key:select:a|b|c")] = None,
) -> None:
    """Create a tenant with its own fields."""
    _open_diary()
    fields = []
    for spec in field or []:
        parts = spec.split(":")
        key, ftype = parts[0], (parts[1] if len(parts) > 1 else "text")
        options = parts[2].split("|") if len(parts) > 2 else []
        fields.append({"key": key, "type": ftype, "label": key, "options": options})
    with db.session() as conn:
        try:
            tenant = store.create_tenant(
                conn, slug=slug, name=name or slug.replace("-", " ").title(),
                color=color, prompt=prompt, fields=fields,
            )
        except ValidationError as exc:
            _die(str(exc))
    out.print(f"[green]created[/] [bold]{tenant['slug']}[/] with {len(tenant['fields'])} field(s)")


@tenant_cli.command("rm")
def tenant_rm(slug: Annotated[str, typer.Argument()]) -> None:
    """Delete a tenant and everything in it."""
    _open_diary()
    with db.session() as conn:
        try:
            tenant = store.get_tenant(conn, slug)
        except store.NotFound as exc:
            _die(str(exc))
        count = len(store.list_entries(conn, tenant=slug, limit=100000))
        typer.confirm(
            f"Delete tenant '{tenant['name']}' and its {count} entr{'y' if count == 1 else 'ies'}?",
            abort=True,
        )
        store.delete_tenant(conn, slug)
    out.print(f"[green]deleted[/] {slug}")


@cli.command()
def where() -> None:
    """Print where the data lives."""
    from . import unlock as _u

    encrypted = _u.crypto.Vault.exists(_u.vault_path())
    out.print(f"mode    {'encrypted' if encrypted else 'plaintext'}")
    if encrypted:
        out.print(f"diary   {_u.secure_db_path()}")
        out.print(f"vault   {_u.vault_path()}")
    out.print(f"db      {config.db_path()}")
    out.print(f"data    {config.data_dir()}")


@cli.command()
def app(
    shortcut: Annotated[str | None, typer.Option("--shortcut",
        help="Global quick-log shortcut, e.g. cmd+shift+d.")] = None,
) -> None:
    """Open the Daybook desktop window, with menu bar item and global shortcut."""
    from . import hotkey
    from .desktop import main as run_app

    chosen = shortcut or config.QUICK_SHORTCUT
    try:
        hotkey.parse(chosen)
    except hotkey.HotkeyError as exc:
        _die(f"{exc}. Try something like cmd+shift+d.")
    run_app(chosen)


@cli.command()
def encrypt() -> None:
    """Turn on encryption, moving an existing plaintext diary into it."""
    from . import unlock as _u

    if _u.crypto.Vault.exists(_u.vault_path()):
        _die("this diary is already encrypted")

    pending = _u.count_plaintext_entries()
    out.print("\n[bold]Encrypting your diary[/]")
    out.print("[dim]The password below is the only thing protecting it. "
              "You will get a recovery key too.[/]\n")
    if pending:
        out.print(f"[dim]{pending} existing entr{'y' if pending == 1 else 'ies'} "
                  "will be moved in and encrypted.[/]\n")

    password = typer.prompt("New password", hide_input=True, confirmation_prompt=True)
    if len(password) < 8:
        _die("use at least 8 characters")

    session, recovery = _u.create(password)
    imported = session.import_plaintext() if pending else 0

    out.print("\n[bold yellow]Recovery key, shown once:[/]")
    out.print(f"\n    [bold]{recovery}[/]\n")
    out.print("[dim]Save it in your password manager. Without it, a forgotten "
              "password means the diary is unrecoverable.[/]")
    if imported:
        out.print(f"\n[green]moved[/] {imported} entr{'y' if imported == 1 else 'ies'} "
                  "into the encrypted diary")
        out.print(f"[dim]The old plaintext file is still at {_u.plaintext_db_path()}. "
                  "Delete it once you have checked everything is there.[/]")

    if typer.confirm("\nEnable Touch ID for this diary?", default=True):
        try:
            tier = session.enable_touch_id()
            _report_tier(tier)
        except Exception as exc:  # noqa: BLE001
            err.print(f"[yellow]Could not enable Touch ID:[/] {exc}")
    session.close()


@cli.command("passwd")
def change_password() -> None:
    """Change the diary password."""
    _open_diary()
    from . import unlock as _u

    vault = _u.crypto.Vault.load(_u.vault_path())
    current = typer.prompt("Current password", hide_input=True)
    try:
        master = vault.unlock(current, kind="password")
    except _u.crypto.BadPassword:
        _die("wrong password")
    new = typer.prompt("New password", hide_input=True, confirmation_prompt=True)
    if len(new) < 8:
        _die("use at least 8 characters")
    vault.set_password(master, new)
    out.print("[green]password changed[/] [dim]the diary itself was not re-encrypted[/]")


@cli.command("keyring")
def keyring_cmd(
    disable: Annotated[bool, typer.Option("--disable", help="Forget the stored key.")] = False,
) -> None:
    """Remember the key in the OS credential store (macOS, Windows, Linux).

    Lets background apps unlock without a password: `day mcp` started by an
    AI client, `day serve` and scheduled jobs. Anything that runs as you while
    you are logged in can then read the diary. Turn it off with --disable.
    """
    from . import keystore
    from . import unlock as _u

    if disable:
        keystore.forget()
        out.print("[green]Stored key forgotten.[/] Background apps need you to unlock again.")
        return
    usable, reason = keystore.available()
    if not usable:
        _die(reason)
    if not _u.crypto.Vault.exists(_u.vault_path()):
        _die("the diary is not encrypted, so there is no key to store. "
             "Background apps can already open it.")
    password = typer.prompt("Password", hide_input=True)
    try:
        session = _u.with_password(password)
    except _u.crypto.BadPassword:
        _die("wrong password")
    try:
        session.enable_keyring()
    finally:
        session.close()
    out.print("[green]Key stored in the OS credential store.[/]")
    out.print("[dim]Background apps such as `day mcp` can now unlock the diary while "
              "you are logged in. Undo with: day keyring --disable[/]")


@cli.command("touchid")
def touch_id(
    disable: Annotated[bool, typer.Option("--disable", help="Forget the stored key.")] = False,
) -> None:
    """Enable or disable Touch ID unlock."""
    from . import keychain

    if disable:
        keychain.forget()
        out.print("[green]Touch ID disabled.[/]")
        return

    available = keychain.availability()
    if not available.usable:
        _die(available.reason or "Touch ID is not available on this Mac")

    from . import unlock as _u

    if not _u.crypto.Vault.exists(_u.vault_path()):
        _die("encrypt the diary first with: day encrypt")

    password = typer.prompt("Password", hide_input=True)
    try:
        session = _u.with_password(password)
    except _u.crypto.BadPassword:
        _die("wrong password")
    try:
        _report_tier(session.enable_touch_id())
    finally:
        session.close()


@cli.command()
def recovery(
    reset: Annotated[bool, typer.Option("--reset", help="Issue a new key, invalidating the old one.")] = False,
    save: Annotated[str | None, typer.Option("--save", help="Also write it to this file.")] = None,
) -> None:
    """Issue a fresh recovery key.

    The current key cannot be shown again: it is the input to the function
    that unwraps the stored copy, so the diary genuinely does not know it.
    Resetting is the only option, and it invalidates the old key.
    """
    from . import unlock as _u

    if not _u.crypto.Vault.exists(_u.vault_path()):
        _die("this diary is not encrypted yet; run: day encrypt")
    if not reset:
        out.print("A recovery key cannot be re-displayed, only replaced.")
        out.print("[dim]Run [bold]day recovery --reset[/bold] to issue a new one "
                  "and invalidate the current one.[/]")
        raise typer.Exit(0)

    password = typer.prompt("Password", hide_input=True)
    try:
        session = _u.with_password(password)
    except _u.crypto.BadPassword:
        _die("wrong password")

    try:
        new_key = session.reset_recovery_key()
    finally:
        session.close()

    out.print("\n[bold yellow]New recovery key, shown once:[/]")
    out.print(f"\n    [bold]{new_key}[/]\n")
    out.print("[dim]The previous key no longer works.[/]")

    if save:
        target = Path(save).expanduser()
        target.write_text(
            "Daybook recovery key\n====================\n\n"
            f"{new_key}\n\nAnyone holding this can read the diary.\n"
        )
        target.chmod(0o600)
        out.print(f"[green]written[/] {target} [dim](mode 600)[/]")

    try:
        clipboard.copy(new_key)
        out.print("[dim]Also copied to the clipboard.[/]")
    except Exception:  # noqa: BLE001 - copying is a convenience, not the point
        pass


@mcp_cli.callback(invoke_without_command=True)
def mcp_root(ctx: typer.Context) -> None:
    """Run the MCP server over stdio. AI clients start this command themselves.

    It prints nothing on stdout except MCP messages.
    """
    if ctx.invoked_subcommand is None:
        from .mcp_server import run_stdio

        run_stdio()


def _client_or_die(name: str):
    from . import clients

    known = clients.all_clients()
    if name not in known:
        _die(f"unknown client '{name}'. Known: {', '.join(known)}")
    return known[name]


@mcp_cli.command("clients")
def mcp_clients() -> None:
    """List the AI clients that `day mcp install` and `day mcp config` know."""
    from . import clients

    table = Table(box=None, pad_edge=False)
    table.add_column("client")
    table.add_column("name")
    table.add_column("install")
    table.add_column("config file", overflow="fold")
    for c in clients.all_clients().values():
        how = {"print": "print only", "cli": "via claude CLI"}.get(c.kind, "yes")
        table.add_row(c.key, c.label, how, str(c.path or ""))
    out.print(table)


@mcp_cli.command("config")
def mcp_config(
    client: Annotated[str, typer.Argument(help="Client key; see `day mcp clients`.")],
    uvx: Annotated[bool, typer.Option("--uvx", help="Launch with `uvx --from daybook-diary` instead of this install.")] = False,
) -> None:
    """Print the config snippet for an AI client."""
    from . import clients

    c = _client_or_die(client)
    command, args = clients.launch_command(use_uvx=uvx)
    if c.path:
        err.print(f"[dim]{c.label}: {c.path}[/]")
    if c.note:
        err.print(f"[dim]{c.note}[/]")
    print(c.snippet(command, args))


@mcp_cli.command("install")
def mcp_install(
    client: Annotated[str, typer.Argument(help="Client key; see `day mcp clients`.")],
    uvx: Annotated[bool, typer.Option("--uvx", help="Launch with `uvx --from daybook-diary` instead of this install.")] = False,
) -> None:
    """Add Daybook to an AI client's MCP config (keeps a .bak of the old file)."""
    from . import clients

    c = _client_or_die(client)
    command, args = clients.launch_command(use_uvx=uvx)
    try:
        done = clients.install(c, command, args)
    except ValueError as exc:
        _die(str(exc))
    out.print(f"[green]{c.label}:[/] {done}")
    if c.note:
        out.print(f"[dim]{c.note}[/]")
    out.print("[dim]Restart the client, or reload its MCP servers, to pick it up.[/]")
    _mcp_unlock_hint()


def _mcp_unlock_hint() -> None:
    from . import keystore
    from . import unlock as _u

    if _u.is_encrypted_diary() and not keystore.is_enrolled() and not keychain_ready():
        out.print("[yellow]Your diary is encrypted.[/] AI clients can use it while `day serve` "
                  "runs unlocked, or always after you run: [bold]day keyring[/]")


@mcp_cli.command("share")
def mcp_share(
    tenants: Annotated[list[str] | None, typer.Argument(help="Tenant slugs AI clients may see.")] = None,
    all_tenants: Annotated[bool, typer.Option("--all", help="Share every tenant.")] = False,
) -> None:
    """Choose which tenants AI clients can read and write. Default: work.

    An AI client sends what it reads to its model provider, so share only
    what you are happy to send.
    """
    from . import mcp_server

    if all_tenants:
        mcp_server.set_shared_tenants(None)
    elif tenants:
        _open_diary()
        with db.session() as conn:
            known = {t["slug"] for t in store.list_tenants(conn)}
        unknown = [t for t in tenants if t not in known]
        if unknown:
            _die(f"unknown tenant: {', '.join(unknown)}")
        mcp_server.set_shared_tenants(tenants)
    shared = mcp_server.shared_tenants()
    out.print("Shared with AI clients: " + ("[bold]all tenants[/]" if shared is None else
                                              ", ".join(shared) or "[dim]none[/]"))


def main() -> None:
    import sys

    if sys.platform == "win32":
        # Windows consoles may default to a legacy code page; entries hold any text.
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
    cli()
