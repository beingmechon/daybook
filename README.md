# Daybook

[![CI](https://github.com/beingmechon/daybook/actions/workflows/ci.yml/badge.svg)](https://github.com/beingmechon/daybook/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/daybook-diary)](https://pypi.org/project/daybook-diary/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

<!-- mcp-name: io.github.beingmechon/daybook -->

A local-first, encrypted diary and work log. Log what you actually did each
day from the terminal, a browser, a desktop window, or **any AI client that
speaks MCP**: Claude, Kiro, VS Code, Cursor, Windsurf, Zed, Codex, Gemini,
Cline, Continue and JetBrains AI. Runs on macOS, Linux and Windows.

Entries go into tenants that each keep their own shape. Work records a
project and a status. Health records a kind and a duration. Learning records
a topic and a review interval. These are not tags on a shared stream. A
tenant owns the fields its entries carry, the stats they roll up into, and
the export you get out. Log an entry to Work with a `mood` field and it is
rejected, because `mood` belongs to Personal.

Everything stays on your machine, in one file you can encrypt.

## Install

Needs [uv](https://docs.astral.sh/uv/getting-started/installation/) (it
installs Python for you). The same commands work on macOS, Linux and
Windows.

```bash
uv tool install daybook-diary
```

Add the desktop window, and Touch ID on a Mac:

```bash
uv tool install "daybook-diary[desktop,touchid]"
```

Or run it once without installing: `uvx daybook-diary today`.

On Linux, the desktop window also needs GTK and WebKit
(`sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1`).

## Use it

Log something:

```bash
day log "Fixed the rule versioning bug" -t work -m 95 -s project=courtroom -s status=done
```

Read it back:

```bash
day today
day week -n 14
day search "versioning"
day stats -t work
```

Serve the web UI, the JSON API and the MCP endpoint:

```bash
day serve --open
```

This listens on http://127.0.0.1:8420 only. Open the link that it prints:
the link carries a token, and the API refuses requests without it. Run
`day serve --print-url` to see the link again.

## Use it from AI clients (MCP)

`day mcp` is an [MCP](https://modelcontextprotocol.io) server. An AI client
starts it and can then log and read your entries.

**One command per client.** This writes the client's config file and keeps
a `.bak` copy of the old one:

```bash
day mcp install claude-desktop   # or: claude-code, kiro, vscode, cursor,
                                 #     windsurf, gemini, codex, continue
day mcp clients                  # every client, and where its config lives
day mcp config zed               # print a snippet to paste (Zed, Cline, JetBrains)
```

**One click:**
[Add to Cursor](cursor://anysphere.cursor-deeplink/mcp/install?name=daybook&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyJkYXlib29rLWRpYXJ5IiwibWNwIl19) ·
[Add to Kiro](https://kiro.dev/launch/mcp/add?name=daybook&config=%7B%22command%22%3A%22uvx%22%2C%22args%22%3A%5B%22daybook-diary%22%2C%22mcp%22%5D%7D)

**By hand.** Most clients take this JSON (VS Code uses `"servers"` and
adds `"type": "stdio"`):

```json
{
  "mcpServers": {
    "daybook": { "command": "uvx", "args": ["daybook-diary", "mcp"] }
  }
}
```

```bash
claude mcp add --scope user daybook -- uvx daybook-diary mcp            # Claude Code
code --add-mcp '{"name":"daybook","command":"uvx","args":["daybook-diary","mcp"]}'   # VS Code
codex mcp add daybook -- uvx daybook-diary mcp                         # Codex CLI
```

Clients that prefer a URL can use `http://127.0.0.1:8420/mcp` while
`day serve` runs. Send the header `Authorization: Bearer <token>`. The token
is in the `api-token` file in the folder that `day where` prints.

**What the AI gets.**

| Kind | Name | What it does |
|---|---|---|
| Tool | `daybook_list_tenants` | Tenants it may use, with their fields |
| Tool | `daybook_add_entry` | Log an entry |
| Tool | `daybook_get_entries` | Entries for a day or a date range |
| Tool | `daybook_search_entries` | Full-text search |
| Tool | `daybook_update_entry` | Edit an entry |
| Tool | `daybook_delete_entry` | Delete an entry (needs `confirm=true`) |
| Tool | `daybook_stats` | Totals, breakdown and streak |
| Resource | `daybook://today`, `daybook://day/{date}` | A day as Markdown |
| Prompt | `standup`, `weekly_review`, `log_my_work` | Ready-made requests |

Every tool declares MCP hints (read-only, destructive, idempotent), so a
client can ask you before it changes anything.

**Privacy.** An AI client sends what it reads to its model provider. AI
clients see only the **work** tenant until you share more:

```bash
day mcp share work learning   # these tenants only
day mcp share --all           # every tenant
```

**Encrypted diaries.** The MCP server never asks for your password. It uses
the first of these that works:

1. `day serve` or the app runs and is unlocked: the server forwards to it.
2. You ran `day keyring` once: it unlocks with the key stored in the OS
   credential store (macOS Keychain, Windows Credential Locker, Linux
   Secret Service). It closes the diary again after 90 idle seconds.
3. You ran `day touchid` on a Mac: macOS asks for your fingerprint.

If none works, the AI client gets an error that tells you what to run.

Export to Markdown:

```bash
day export -t work --since 2026-09-01 > work-september.md
```

## The desktop app (macOS)

Run `day app` (needs the `desktop` extra), or build a `.app` bundle from a
source checkout:

```bash
./scripts/build_app.sh
open dist/Daybook.app
```

First launch asks for a password, shows a recovery key once (copy it, or
save it to a file), and offers Touch ID. Everything after that is behind the
lock screen.

The app also puts an item in the menu bar and claims a global shortcut,
**⇧⌘D**, that opens a small capture window from anywhere. Type, press Enter,
and it is logged. `Cmd`+`1`-`9` switches tenant without leaving the keyboard,
Esc closes.

```bash
day app --shortcut ctrl+alt+space    # if something else owns ⇧⌘D
```

Set `DAYBOOK_SHORTCUT` to make a different shortcut the default. Whether the
shortcut and the menu bar item actually attached is recorded in
`app.log` in the data folder (see `day where`) on every launch, because a shortcut silently stolen by
another app is otherwise invisible.

The icon is `packaging/icon.svg`; rebuild the `.icns` with
`./scripts/make_icon.sh` (needs `brew install cairo`).

The build is ad-hoc signed, which is enough to run on your own Mac. It is
tied to that exact build, so rebuilding means re-enabling Touch ID once; your
password and recovery key are unaffected.

On Windows and Linux, `day app` opens the same window (WebView2 on
Windows, GTK or Qt on Linux). The menu bar item and the global shortcut are
macOS-only for now; see [docs/ROADMAP.md](docs/ROADMAP.md).

## Tenants

Four exist on first run: work, personal, health, learning. Add your own:

```bash
day tenant add reading --name Reading \
  -f book:text \
  -f format:select:paper|ebook|audio
```

`key:type` or `key:select:a|b|c`. Types are `text`, `number`, `select`.

A `select` with options is a closed list and rejects anything else. A `text`
field is open, and the composer suggests values you have used before without
refusing new ones. That is why `project` is open: you should not have to
edit a schema to start a new project.

List what you have:

```bash
day tenant list
```

Deleting a tenant deletes its entries. It asks first, and tells you how many.

## Encryption

Turn it on:

```bash
day encrypt
```

That sets a password, prints a recovery key once, moves any existing
plaintext entries in, and offers Touch ID. After it, every `day` command asks
to unlock.

Manage it:

```bash
day passwd              # change the password, instantly, without re-encrypting
day touchid             # enable Touch ID (macOS)
day touchid --disable   # forget the stored key
day keyring             # store the key in the OS credential store (any OS)
day keyring --disable   # forget it
day recovery --reset    # issue a new recovery key, invalidating the old one
```

`day keyring` lets background apps unlock the diary without asking: `day
mcp` started by an AI client, and scheduled jobs. The trade is the same as
the Touch ID convenience tier: anything that runs as you while you are
logged in can read the key. The file on disk stays protected while the
machine is off, locked or stolen.

A recovery key can never be shown again, only replaced. It is the input to
the function that unwraps the stored copy, so the diary genuinely does not
know it.

The whole database is one AES-256-GCM blob. While unlocked it lives in memory
and never touches the disk in the clear. A stolen laptop, a Time Machine
backup or a synced folder gives up nothing.

**Touch ID is convenience, not protection, unless you build with a paid Apple
Developer ID.** The fingerprint is genuinely checked, but without that
signing identity the key sits in your login keychain rather than behind an
enforced gate. The app tells you which tier you have. Your password is the
real protection either way.

Read [docs/security.md](docs/security.md) before trusting any of this. It
includes what is deliberately *not* protected.

**There is no backdoor.** Lose the password, the recovery key and the
Keychain entry and the diary is gone. Put the recovery key in your password
manager.

## Where the data lives

```bash
day where
```

The data folder is `~/.daybook` if it exists (every install before 0.2.0
used it). Otherwise it is the OS data folder:

| OS | Folder |
|---|---|
| macOS | `~/Library/Application Support/daybook` |
| Windows | `%LOCALAPPDATA%\daybook` |
| Linux | `$XDG_DATA_HOME/daybook` (default `~/.local/share/daybook`) |

Inside it: `daybook.dbx` and `vault.json` when encrypted, `daybook.db` when
not, `api-token` for the local API, and `mcp.json` for the tenants AI
clients may see. Back up the whole folder. Move it with `DAYBOOK_HOME`, or
point at one database with `DAYBOOK_DB`.

An encrypted diary is open in one process at a time; a lock file keeps the
app, `day serve` and `day mcp` from fighting over it. `day mcp` therefore
talks to a running `day serve` instead of opening the file itself.

## Try it without touching your diary

```bash
./scripts/demo.sh
```

Seeds a few days into `/tmp/daybook-demo` and serves on 8420. Your real diary
stays untouched.

## Keyboard

In the browser UI:

- `1`-`9` switch tenant
- arrow left and right move a day
- `Cmd`/`Ctrl` + `Enter` logs the entry you are typing

## API

`day serve` also exposes a JSON API, documented at `/api/docs`. Every
request needs `Authorization: Bearer <token>` (the `api-token` file), and
the server accepts only loopback `Host` names and its own `Origin`. That
blocks other local users and DNS rebinding from web pages.

| Method | Path | What |
| --- | --- | --- |
| GET | `/api/tenants` | List tenants and their field schemas |
| POST | `/api/tenants` | Create a tenant |
| PATCH | `/api/tenants/{slug}` | Rename, recolour, or change fields |
| DELETE | `/api/tenants/{slug}` | Delete a tenant and its entries |
| GET | `/api/entries` | Filter by `tenant`, `day`, `since`, `until`, `q` |
| GET | `/api/entries/{id}` | One entry |
| POST | `/api/entries` | Create an entry |
| PATCH | `/api/entries/{id}` | Edit, or move between tenants |
| DELETE | `/api/entries/{id}` | Delete an entry |
| GET | `/api/stats` | Per-tenant totals, breakdown, streak |
| GET | `/api/days` | Which tenants have entries on which days |
| GET | `/api/values` | Values already used per field |
| GET | `/api/export` | Markdown |

Moving an entry between tenants revalidates its fields against the
destination. Fields that do not exist there are dropped rather than carried
along as dead weight.

## End-of-day logger

`scripts/eod_log.py` writes your day's git work to Daybook. It reads your
commits from every git repository under one folder and writes one Work entry
per project per day. Clones of one repository count once.

Preview a day. This writes nothing:

```bash
~/.local/share/uv/tools/daybook/bin/python scripts/eod_log.py --dry-run --day 2026-12-05
```

Run it without `--dry-run` to write the entries. A run covers the days since
the last successful run, up to 14 days. Entries that the script wrote carry
the text `(auto-logged by eod_log)`. Later runs update those entries and do
not add duplicates.

The script needs the diary unlocked. It uses a running `day serve` first.
If no server runs, it uses Touch ID when you enabled it with `day touchid`.
If neither is available, it shows a macOS notification and writes nothing.
It never stores your password.

Settings are in `eod.json` in the data folder. All keys are optional:

```json
{
  "projects_dir": "~/Projects",
  "authors": ["your-git-name", "you@example.com"],
  "tenant": "work",
  "first_day": "2026-01-01",
  "aliases": {"remote-repo-name": "Project name"}
}
```

To run it every evening, load a launchd agent that runs the command above
with `StartCalendarInterval` (for example 19:00) and `RunAtLoad`. launchd
runs a time that the Mac slept through when the Mac wakes.

## Development

```bash
git clone https://github.com/beingmechon/daybook && cd daybook
uv sync --all-extras
uv run pytest
uv tool install --editable ".[desktop,touchid]"   # put your checkout's `day` on PATH
DAYBOOK_KEYCHAIN_TESTS=1 uv run pytest tests/test_keychain.py   # touches the real keychain
```

CI runs the tests on Ubuntu, macOS and Windows with Python 3.12 and 3.13.
Pushing a `v*` tag publishes to PyPI through Trusted Publishing and to the
MCP Registry.

Layout:

- `crypto.py` key wrapping, scrypt, recovery keys
- `hotkey.py` the global shortcut, via Carbon
- `menubar.py` the menu bar item
- `keychain.py` Touch ID, and the two tiers it can achieve
- `keystore.py` the stored key in the OS credential store, on any OS
- `mcp_server.py` the MCP server: tools, resources, prompts, unlock order
- `clients.py` config files of AI clients, for `day mcp install`
- `secure.py` the encrypted file and its in-memory database
- `unlock.py` the single definition of "unlocked"
- `desktop.py` the desktop window and its lock screen
- `db.py` schema, connections, FTS triggers
- `tenants.py` starter tenants and field validation
- `store.py` every read and write, shared by the API and the CLI
- `api.py` HTTP routes, the token guard, `/mcp`, and static hosting
- `cli.py` the `day` command
- `web/` the UI, vanilla HTML, CSS, and JS with no build step

The CLI and the web UI both go through `store.py`, so they cannot drift apart
on validation.

## Licence

MIT. See `LICENSE`.
