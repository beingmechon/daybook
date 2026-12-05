# Daybook

A self-hosted, encrypted diary for logging what you actually did each day,
split into tenants that each keep their own shape. Runs as a Mac app or from
the terminal.

Work records a project and a status. Health records a kind and a duration.
Learning records a topic and a review interval. These are not tags on a shared
stream. A tenant owns the fields its entries carry, the stats they roll up
into, and the export you get out. Log an entry to Work with a `mood` field and
it is rejected, because `mood` belongs to Personal.

Capture from the terminal, review in a window. Both hit the same encrypted
file.

## The Mac app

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
`~/.daybook/app.log` on every launch, because a shortcut silently stolen by
another app is otherwise invisible.

The icon is `packaging/icon.svg`; rebuild the `.icns` with
`./scripts/make_icon.sh` (needs `brew install cairo`).

The build is ad-hoc signed, which is enough to run on your own Mac. It is
tied to that exact build, so rebuilding means re-enabling Touch ID once; your
password and recovery key are unaffected.

## Install

Needs Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
git clone <your-remote> daybook && cd daybook && uv sync
```

Install the `day` command onto your PATH:

```bash
uv tool install --editable .
```

Or skip that and prefix everything with `uv run`.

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

Open the app window:

```bash
day app
```

Or serve the UI to a browser instead:

```bash
day serve
```

That serves http://127.0.0.1:8420, loopback only. Do not put the port on a
public interface: once the diary is unlocked, the API answers without asking
again.

Export to Markdown:

```bash
day export -t work --since 2026-09-01 > work-september.md
```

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
day touchid             # enable Touch ID
day touchid --disable   # forget the stored key
day recovery --reset    # issue a new recovery key, invalidating the old one
```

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

Encrypted: `~/.daybook/daybook.dbx` plus `~/.daybook/vault.json`. Unencrypted:
`~/.daybook/daybook.db`. Back up the whole `~/.daybook` directory. Override
with `DAYBOOK_DB`, or move it with `DAYBOOK_HOME`.

Both are readable by one process at a time; a lock file keeps the app and the
CLI from fighting over the file.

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

`day serve` also exposes a JSON API, documented at `/api/docs`.

| Method | Path | What |
| --- | --- | --- |
| GET | `/api/tenants` | List tenants and their field schemas |
| POST | `/api/tenants` | Create a tenant |
| PATCH | `/api/tenants/{slug}` | Rename, recolour, or change fields |
| DELETE | `/api/tenants/{slug}` | Delete a tenant and its entries |
| GET | `/api/entries` | Filter by `tenant`, `day`, `since`, `until`, `q` |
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

Settings are in `~/.daybook/eod.json`. All keys are optional:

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
uv run pytest                                              # 122 tests
DAYBOOK_KEYCHAIN_TESTS=1 uv run pytest tests/test_keychain.py   # touches the real keychain
```

Layout:

- `crypto.py` key wrapping, scrypt, recovery keys
- `hotkey.py` the global shortcut, via Carbon
- `menubar.py` the menu bar item
- `keychain.py` Touch ID, and the two tiers it can achieve
- `secure.py` the encrypted file and its in-memory database
- `unlock.py` the single definition of "unlocked"
- `desktop.py` the Mac window and its lock screen
- `db.py` schema, connections, FTS triggers
- `tenants.py` starter tenants and field validation
- `store.py` every read and write, shared by the API and the CLI
- `api.py` HTTP routes and static hosting
- `cli.py` the `day` command
- `web/` the UI, vanilla HTML, CSS, and JS with no build step

The CLI and the web UI both go through `store.py`, so they cannot drift apart
on validation.

## Licence

MIT. See `LICENSE`.
