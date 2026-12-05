"""Config snippets and installers for AI clients that speak MCP.

Each client keeps its MCP servers in its own file and shape. ``day mcp
install <client>`` merges a "daybook" server into that file, and keeps a
``.bak`` copy of the old file. ``day mcp config <client>`` only prints the
snippet. Clients whose files may hold comments (Zed, JetBrains) are
print-only, because rewriting them would drop the comments.

Sources (checked 2026-12): the docs of each client, linked in docs/ROADMAP.md.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

NAME = "daybook"
PACKAGE = "daybook-diary"


def launch_command(use_uvx: bool = False) -> tuple[str, list[str]]:
    """The command an AI client runs to start the stdio server."""
    if use_uvx:
        return "uvx", [PACKAGE, "mcp"]
    exe = shutil.which("day")
    if exe:
        return str(Path(exe).resolve()), ["mcp"]
    return sys.executable, ["-m", "daybook.mcp_server"]


def _home() -> Path:
    return Path.home()


def _appdata() -> Path:
    return Path(os.environ.get("APPDATA", _home() / "AppData" / "Roaming"))


def _per_os(mac: Path, win: Path, linux: Path) -> Path:
    if sys.platform == "darwin":
        return mac
    if sys.platform == "win32":
        return win
    return linux


@dataclass
class Client:
    key: str
    label: str
    kind: str  # "json", "toml", "yaml", "cli" or "print"
    path: Path | None = None
    root: str = "mcpServers"
    stdio_type: str | None = None  # some clients want "type": "stdio"
    note: str = ""

    def entry(self, command: str, args: list[str]) -> dict:
        data: dict = {"command": command, "args": args}
        if self.stdio_type:
            data = {"type": self.stdio_type, **data}
        return data

    def snippet(self, command: str, args: list[str]) -> str:
        if self.kind == "toml":
            return f'[mcp_servers.{NAME}]\ncommand = {json.dumps(command)}\nargs = {json.dumps(args)}\n'
        if self.kind == "yaml":
            return _yaml(command, args)
        if self.kind == "cli":
            return "claude mcp add --transport stdio --scope user daybook -- " + " ".join(
                _quote(x) for x in [command, *args])
        return json.dumps({self.root: {NAME: self.entry(command, args)}}, indent=2)


def _quote(value: str) -> str:
    return f'"{value}"' if any(c in value for c in ' \t"') else value


def _yaml(command: str, args: list[str]) -> str:
    lines = ["name: Daybook", "version: 0.0.1", "schema: v1", "mcpServers:",
             f"  - name: {NAME}", "    type: stdio", f"    command: {json.dumps(command)}", "    args:"]
    lines += [f"      - {json.dumps(a)}" for a in args]
    return "\n".join(lines) + "\n"


def all_clients() -> dict[str, Client]:
    h = _home()
    clients = [
        Client("claude-desktop", "Claude Desktop", "json", _per_os(
            h / "Library/Application Support/Claude/claude_desktop_config.json",
            _appdata() / "Claude/claude_desktop_config.json",
            h / ".config/Claude/claude_desktop_config.json")),
        Client("claude-code", "Claude Code", "cli",
               note="Runs `claude mcp add` (user scope). Project scope: put the JSON in .mcp.json."),
        Client("kiro", "Kiro", "json", h / ".kiro/settings/mcp.json"),
        Client("vscode", "VS Code (GitHub Copilot)", "json", _per_os(
            h / "Library/Application Support/Code/User/mcp.json",
            _appdata() / "Code/User/mcp.json",
            h / ".config/Code/User/mcp.json"), root="servers", stdio_type="stdio"),
        Client("cursor", "Cursor (Grok Build)", "json", h / ".cursor/mcp.json"),
        Client("windsurf", "Windsurf", "json", h / ".codeium/windsurf/mcp_config.json",
               note="Devin Desktop (renamed Windsurf) may read ~/.config/devin/mcp_config.json instead."),
        Client("gemini", "Gemini CLI", "json", h / ".gemini/settings.json"),
        Client("codex", "Codex CLI", "toml", h / ".codex/config.toml"),
        Client("continue", "Continue", "yaml", h / ".continue/mcpServers/daybook.yaml"),
        Client("cline", "Cline", "print",
               note="Paste into Cline's MCP settings (MCP Servers panel, Configure)."),
        Client("zed", "Zed", "print", root="context_servers",
               note="Paste into Zed settings.json under context_servers."),
        Client("jetbrains", "JetBrains AI Assistant", "print",
               note="Settings > Tools > AI Assistant > Model Context Protocol > Add > As JSON."),
    ]
    return {c.key: c for c in clients}


def install(client: Client, command: str, args: list[str]) -> str:
    """Add the daybook server to the client's config. Returns what was done."""
    if client.kind == "print":
        raise ValueError(f"{client.label} is print-only. Run: day mcp config {client.key}")
    if client.kind == "cli":
        claude = shutil.which("claude")
        if not claude:
            raise ValueError("the `claude` command is not on PATH. Run: day mcp config claude-code")
        subprocess.run([claude, "mcp", "remove", "--scope", "user", NAME],
                       capture_output=True, check=False)
        done = subprocess.run([claude, "mcp", "add", "--transport", "stdio", "--scope", "user",
                               NAME, "--", command, *args], capture_output=True, text=True)
        if done.returncode != 0:
            raise ValueError(done.stderr.strip() or done.stdout.strip())
        return "added to Claude Code (user scope)"

    path = client.path
    assert path is not None
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))

    if client.kind == "yaml":
        path.write_text(_yaml(command, args))
    elif client.kind == "toml":
        text = path.read_text() if path.exists() else ""
        if f"[mcp_servers.{NAME}]" in text:
            raise ValueError(f"{path} already has [mcp_servers.{NAME}]; edit it by hand or remove it first")
        sep = "" if not text or text.endswith("\n\n") else ("\n" if text.endswith("\n") else "\n\n")
        path.write_text(text + sep + client.snippet(command, args))
    else:
        try:
            data = json.loads(path.read_text()) if path.exists() and path.read_text().strip() else {}
        except ValueError as exc:
            raise ValueError(f"{path} is not plain JSON ({exc}); add this by hand:\n"
                             + client.snippet(command, args)) from None
        data.setdefault(client.root, {})[NAME] = client.entry(command, args)
        path.write_text(json.dumps(data, indent=2) + "\n")
    return f"wrote {path}"
