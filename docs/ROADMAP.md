# Daybook roadmap: from macOS tool to cross-platform app for AI clients

Status: Phases 1 and 2 are built on branch feat/cross-platform-mcp (v0.2.0, 2026-12-05). Phases 3 and 4 are open. Research basis: MCP spec 2026-07-28, `mcp`
Python SDK 2.3.0, and the client docs listed in each phase.

## Goal

Daybook installs on macOS, Linux and Windows with one command. Any AI client
that speaks MCP can log and read entries: Claude Desktop, Claude Code, Kiro,
VS Code (Copilot), Cursor (now Grok Build), Windsurf (now Devin Desktop),
Zed, Codex, Antigravity/Gemini CLI, Cline, Continue and JetBrains AI. The
diary stays local and encrypted, and no AI client ever receives the password.

## What blocks this today

| # | Problem | Where | Effect |
|---|---|---|---|
| 1 | `pyobjc` and `pywebview` are required dependencies | `pyproject.toml` | Install fails on Linux and Windows |
| 2 | The lock check calls `os.kill(pid, 0)` | `secure.py` `_pid_alive` | On Windows this terminates the process that holds the lock |
| 3 | The data folder is always `~/.daybook` | `config.py` | Works everywhere, but is not the OS convention on Windows or Linux |
| 4 | Only one process can open the diary (PID lock) | `secure.py` `LockFile` | An MCP server started by an AI client is locked out while the app or `day serve` runs |
| 5 | An encrypted diary needs a password at a TTY | `cli.py` `_open_diary` | An MCP server has no TTY, so it cannot unlock |
| 6 | The API has no auth and no Host/Origin check | `api.py` | Any local process can read the diary. A web page can too, through DNS rebinding |
| 7 | Touch ID uses the macOS Keychain directly | `keychain.py` | No stored-key unlock on Windows or Linux |
| 8 | Menu bar and global hotkey are AppKit only | `menubar.py`, `hotkey.py` | No tray or hotkey on Windows or Linux |
| 9 | The name `daybook` is taken on PyPI (a 2022 reading-log app). `daybook-mcp` is taken by an active ledger project | PyPI | Daybook needs a different package name |

## Design decisions

1. **One core, optional extras.** The core is the CLI, the API and the MCP
   server. It installs on all three systems. `[desktop]` adds the window,
   tray and hotkey. `[touchid]` adds pyobjc behind `sys_platform == 'darwin'`.
2. **The MCP server talks to the running Daybook first.** `day mcp` (stdio)
   works in this order:
   1. If Daybook runs and is unlocked (the app or `day serve`), forward each
      call to its API with a local token.
   2. Else, if the diary is not encrypted, open it directly.
   3. Else, unlock with the OS keyring or Touch ID, if the user enabled it.
   4. Else, return a tool error that tells the model the exact command to
      unlock. Never ask for the password as a tool argument.

   This fixes problems 4 and 5 without weakening encryption.
3. **Streamable HTTP at `/mcp` inside `day serve`.** Clients that prefer a
   URL connect to `http://127.0.0.1:8420/mcp`. The server checks `Host` and
   `Origin` (the spec requires this) and requires a bearer token. The token
   is in a file that only the user can read.
4. **Use the official SDK.** Use `mcp>=2.3,<3` with `MCPServer`. It serves
   2026-07-28 clients and 2025-era clients. The standalone `fastmcp` adds
   nothing that Daybook needs.
5. **A small, clear tool set.** Every tool sets all four annotations
   (`readOnlyHint`, `destructiveHint`, `idempotentHint`,
   `openWorldHint=false`) and has a typed output schema.

## Phases

### Phase 1: core runs on every OS (v0.2.0) — built

- Split the dependencies into core, `[desktop]` and `[touchid]`. Import
  platform code lazily.
- Replace `os.kill(pid, 0)` with a check that is safe on Windows.
- Use `platformdirs` for new installs. Keep `~/.daybook` when it exists, and
  keep `DAYBOOK_HOME`.
- Add stored-key unlock through `keyring` (macOS Keychain, Windows
  Credential Locker, Linux Secret Service). Keep Touch ID as the macOS
  option. With no keyring backend, fall back to the password only and say so.
- Add a bearer token to the API, plus Host and Origin checks. The web UI gets
  the token from the page that the server sends.
- CI on GitHub Actions: tests on ubuntu, macos and windows with Python 3.12
  and 3.13, using `setup-uv`.
- Choose the PyPI name and publish through Trusted Publishing on `v*` tags.

Done when `uv tool install <name>` works on all three systems, `day log`,
`day serve` and encryption work on each, and CI is green.

### Phase 2: any AI client (v0.2.0) — built

- `day mcp`: a stdio MCP server with the unlock order from design decision 2.
- Tools:
  - `daybook_add_entry`
  - `daybook_get_entries` (one day or a date range)
  - `daybook_search_entries`
  - `daybook_update_entry`
  - `daybook_delete_entry` (needs `confirm=true`; elicitation later, because
    clients support it unevenly)
  - `daybook_list_tenants`
  - `daybook_stats`
- Resources: `daybook://day/{date}` and `daybook://tenant/{slug}`.
- Prompts: `standup` (yesterday and today), `weekly_review`, `log_my_work`.
- `/mcp` Streamable HTTP endpoint inside `day serve` (design decision 3).
- `day mcp install <client>`: writes the correct config for Claude Desktop,
  Claude Code, Kiro, VS Code, Cursor, Windsurf, Zed, Codex, Gemini and
  Antigravity, Cline and Continue. `day mcp config <client>` prints it.
- README: one install snippet per client, an "Add to Cursor" deep link and
  an "Add to Kiro" badge.
- Publish to the official MCP Registry as `io.github.beingmechon/daybook`
  (`server.json`, plus the `mcp-name:` marker in the README).
- A `.mcpb` bundle for one-click install in Claude Desktop. (Not built yet.)
- Privacy note: an AI client sends what it reads to its model provider.
  Per-tenant access control decides which tenants MCP can see. The default
  is Work only.

Done when a smoke test runs every tool in-process, and Claude Code, VS Code
and Kiro each log and read an entry on a real machine.

### Phase 3: desktop app on every OS (v0.4.0)

- pywebview window on Windows (WebView2) and Linux (GTK or Qt).
- Tray icon through `pystray`: appindicator on Linux and Win32 on Windows.
  Keep the AppKit menu bar on macOS.
- Global hotkey through `pynput` on Windows, X11 and macOS. Wayland: use the
  XDG GlobalShortcuts portal where the desktop supports it. Else, document
  the limit.
- Homebrew tap. Then winget and Scoop.
- Native bundles later: Briefcase or PyInstaller, built on each OS in CI.

### Phase 4: features users expect (v0.5.0 and later)

- Tags, and "on this day".
- Import from jrnl, Day One and CSV. Export to JSON and CSV in addition to
  Markdown.
- Standup and weekly reports from the CLI (`day report standup`).
- The end-of-day git logger as `day eod` with a `day eod schedule` command
  for launchd, systemd timers and Windows Task Scheduler.
- Optional sync through a folder (iCloud, Dropbox, Syncthing). The file is
  already encrypted.

## Open questions

- The PyPI name: `daybook-diary`, `daybook-cli` and `daybook-journal` are
  free on 2026-12-05. A pending publisher does not reserve a name, so publish
  soon after you choose.
- Not confirmed in the research: the `vscode:mcp/install` link format, the
  Windsurf/Devin config shape, the final Antigravity CLI paths, and which
  Wayland desktops implement GlobalShortcuts.
