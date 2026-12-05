"""End-of-day logger: turn the day's git work into Daybook entries.

Run it with the Daybook tool's Python so it can import ``daybook``:

    ~/.local/share/uv/tools/daybook/bin/python scripts/eod_log.py [--dry-run] [--day YYYY-MM-DD]

Settings come from ~/.daybook/eod.json (or the file in $DAYBOOK_EOD_CONFIG).
Every key is optional:

    {
      "projects_dir": "~/Projects",          # where to look for git repositories
      "authors": ["you", "you@example.com"], # git --author patterns; default: git config user.name/email
      "tenant": "work",                      # Daybook tenant to write to
      "first_day": "2026-01-01",             # never log days before this
      "aliases": {"remote-repo-name": "Project name"}
    }

What it does:
- Finds every git repository under projects_dir (clones and worktrees included).
- Takes your commits for each day since the last successful run (the last day
  again too, so late-night commits are picked up), up to MAX_CATCHUP_DAYS.
- Groups them by project. Clones of one repository share a remote, so they
  count once. Today also notes uncommitted changes.
- Writes one entry per project per day to the tenant. Entries it wrote
  before carry MARK and are updated in place, never duplicated.

How it reaches the diary, in order:
1. A running, unlocked ``day serve`` (DAYBOOK_HOST / DAYBOOK_PORT, default 127.0.0.1:8420).
2. The key stored by ``day keyring`` (any OS), or Touch ID (``day touchid``).
   A plaintext diary opens directly.
3. Neither: a macOS notification asks you to unlock. The next run catches up.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

try:
    from daybook import config as _daybook_config

    DATA = _daybook_config.data_dir()
except ImportError:  # run with a Python that cannot import daybook
    _daybook_config = None
    DATA = Path.home() / ".daybook"
CONFIG = Path(os.environ.get("DAYBOOK_EOD_CONFIG", DATA / "eod.json")).expanduser()
STATE = DATA / "eod-state.json"
API = f"http://{os.environ.get('DAYBOOK_HOST', '127.0.0.1')}:{os.environ.get('DAYBOOK_PORT', '8420')}"


def _git_identity() -> tuple[str, ...]:
    values = []
    for key in ("user.name", "user.email"):
        out = subprocess.run(["git", "config", "--global", key], capture_output=True, text=True)
        if out.returncode == 0 and out.stdout.strip():
            values.append(out.stdout.strip())
    return tuple(values)


def _load_config() -> dict:
    try:
        return json.loads(CONFIG.read_text())
    except FileNotFoundError:
        return {}
    except ValueError as exc:
        sys.exit(f"{CONFIG} is not valid JSON: {exc}")


_CFG = _load_config()
PROJECTS = Path(_CFG.get("projects_dir", "~/Projects")).expanduser()
TENANT = _CFG.get("tenant", "work")
AUTHORS = tuple(_CFG.get("authors") or _git_identity())
#: Never log days before this (for example, days you back-filled by hand).
FIRST_DAY = dt.date.fromisoformat(_CFG["first_day"]) if _CFG.get("first_day") else dt.date.min
#: Remote repository name -> the name you use for the project.
PROJECT_ALIASES: dict[str, str] = dict(_CFG.get("aliases", {}))
MAX_CATCHUP_DAYS = 14
MARK = "(auto-logged by eod_log)"
MAX_LINES = 15
SKIP_DIRS = {"node_modules", ".venv", "venv", "dist", "build", "_archive"}
MERGE_PREFIXES = ("Merged in ", "Merged ", "Merge ", "merge(", "chore(merge)", "chore: merge", "chore: sync")


def log(msg: str) -> None:
    print(f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def notify(msg: str) -> None:
    script = f'display notification {json.dumps(msg)} with title "Daybook EOD"'
    subprocess.run(["osascript", "-e", script], check=False, capture_output=True)


def git(repo: Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=60)
    return out.stdout if out.returncode == 0 else ""


# --------------------------------------------------------------------------- collect


def find_repos(root: Path, depth: int = 4) -> list[Path]:
    repos: list[Path] = []

    def walk(path: Path, level: int) -> None:
        if (path / ".git").exists():
            repos.append(path)
        if level == depth:
            return
        try:
            children = [c for c in path.iterdir() if c.is_dir() and not c.is_symlink()]
        except OSError:
            return
        for child in children:
            if child.name in SKIP_DIRS or child.name == ".git":
                continue
            walk(child, level + 1)

    walk(root, 0)
    return repos


def project_name(repo: Path) -> str:
    url = git(repo, "remote", "get-url", "origin").strip()
    if url:
        name = url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git")
    else:
        name = repo.relative_to(PROJECTS).as_posix()
    return PROJECT_ALIASES.get(name, name)


def collect(days: list[dt.date], today: dt.date) -> dict[dt.date, dict[str, dict]]:
    """Return {day: {project: {"commits": [(time, subject)], "dirty": int}}}."""
    since = (min(days) - dt.timedelta(days=1)).isoformat()
    wanted = {d.isoformat() for d in days}
    result: dict[dt.date, dict[str, dict]] = defaultdict(dict)
    seen: set = set()
    author_args = [f"--author={a}" for a in AUTHORS]

    for repo in find_repos(PROJECTS):
        name = None
        out = git(repo, "log", "--all", f"--since={since}", *author_args,
                  "--date=format:%Y-%m-%d %H:%M", "--pretty=format:%H\t%ad\t%s")
        for line in out.splitlines():
            parts = line.split("\t", 2)
            if len(parts) != 3:
                continue
            sha, stamp, subject = parts
            day_s, time_s = stamp.split(" ")
            if day_s not in wanted:
                continue
            name = name or project_name(repo)
            if sha in seen or (name, day_s, subject) in seen:
                continue
            seen.update({sha, (name, day_s, subject)})
            slot = result[dt.date.fromisoformat(day_s)].setdefault(name, {"commits": [], "dirty": 0})
            slot["commits"].append((time_s, subject))

        if today in days:
            dirty = [ln for ln in git(repo, "status", "--porcelain").splitlines() if ln.strip()]
            changed_today = 0
            for ln in dirty:
                f = repo / ln[3:].strip().strip('"').split(" -> ")[-1]
                try:
                    if dt.date.fromtimestamp(f.stat().st_mtime) == today:
                        changed_today += 1
                except OSError:
                    pass
            if changed_today:
                name = name or project_name(repo)
                slot = result[today].setdefault(name, {"commits": [], "dirty": 0})
                slot["dirty"] = max(slot["dirty"], changed_today)
    return result


def build_entries(day: dt.date, projects: dict[str, dict]) -> list[dict]:
    entries = []
    for name, data in sorted(projects.items()):
        commits = sorted(data["commits"])
        work = [s for _, s in commits if not s.startswith(MERGE_PREFIXES)]
        merges = len(commits) - len(work)
        lines = work or [s for _, s in commits]
        headline = lines[0] if lines else "uncommitted changes"
        title = f"{name}: {headline}"
        if len(title) > 90:
            title = title[:87].rstrip() + "..."
        body_lines = [f"- {s}" for s in lines[:MAX_LINES]]
        if len(lines) > MAX_LINES:
            body_lines.append(f"- (+{len(lines) - MAX_LINES} more)")
        facts = []
        if commits:
            facts.append(f"{len(commits)} commits" + (f", {merges} merges" if merges else ""))
        if data["dirty"]:
            facts.append(f"{data['dirty']} files changed and not committed")
        body = "\n".join(body_lines + ["", "; ".join(facts) + ".", MARK]).strip()
        entries.append({
            "day": day.isoformat(),
            "at": commits[0][0] if commits else "18:00",
            "title": title,
            "body": body,
            "project": name,
            "status": "done" if commits and not data["dirty"] else "wip",
        })
    return entries


# --------------------------------------------------------------------------- write


class ApiBackend:
    def _call(self, method, path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        headers = {"Content-Type": "application/json"}
        token = _daybook_config.api_token(create=False) if _daybook_config else None
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(API + path, data=data, method=method, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read() or "null")

    def available(self) -> bool:
        try:
            self._call("GET", "/api/tenants")
            return True
        except (urllib.error.URLError, OSError, ValueError):
            return False

    def fields(self):
        t = next(t for t in self._call("GET", "/api/tenants") if t["slug"] == TENANT)
        return {f["key"] for f in t["fields"]}

    def entries(self, day):
        return self._call("GET", f"/api/entries?tenant={TENANT}&day={day}")

    def add(self, payload):
        self._call("POST", "/api/entries", {"tenant": TENANT, **payload})

    def update(self, entry_id, payload):
        self._call("PATCH", f"/api/entries/{entry_id}", payload)

    def close(self):
        pass


class UnlockedBackend:
    """Open the diary in this process: plaintext, or unlocked by keyring / Touch ID."""

    def __init__(self):
        from daybook import db, store, unlock

        self._db, self._store = db, store
        self._session = None
        if unlock.is_encrypted_diary():
            self._session = unlock.unattended()
            if self._session is None:
                raise RuntimeError("no stored key, or Touch ID was cancelled")
        else:
            db.init()

    @staticmethod
    def available() -> bool:
        try:
            from daybook import keychain, keystore, unlock

            if not unlock.is_encrypted_diary():
                return True
            return keystore.is_enrolled() or (keychain.availability().usable and keychain.is_enrolled())
        except Exception:  # noqa: BLE001
            return False

    def fields(self):
        with self._db.session() as conn:
            return {f["key"] for f in self._store.get_tenant(conn, TENANT)["fields"]}

    def entries(self, day):
        with self._db.session() as conn:
            return self._store.list_entries(conn, tenant=TENANT, day=day)

    def add(self, payload):
        with self._db.session() as conn:
            self._store.add_entry(conn, tenant=TENANT, **payload)

    def update(self, entry_id, payload):
        with self._db.session() as conn:
            self._store.update_entry(conn, entry_id, **payload)

    def close(self):
        if self._session is not None:
            self._session.close()


def open_backend():
    api = ApiBackend()
    if api.available():
        return api, "day serve"
    if UnlockedBackend.available():
        try:
            return UnlockedBackend(), "stored key"
        except Exception as exc:  # noqa: BLE001
            log(f"could not unlock: {exc}")
    return None, None


def write(backend, entries: list[dict]) -> tuple[int, int]:
    fields = backend.fields()
    added = updated = 0
    by_day = defaultdict(list)
    for e in entries:
        by_day[e["day"]].append(e)
    for day, items in by_day.items():
        owned = {
            (x.get("meta") or {}).get("project"): x
            for x in backend.entries(day)
            if x.get("body", "").rstrip().endswith(MARK)
        }
        for e in items:
            meta = {k: e[k] for k in ("project", "status") if k in fields}
            payload = {"title": e["title"], "body": e["body"], "day": day, "at": e["at"], "meta": meta}
            current = owned.get(e["project"])
            if current is None:
                backend.add(payload)
                added += 1
            elif (current.get("title"), current.get("body").strip()) != (e["title"], e["body"]):
                payload.pop("day")
                backend.update(current["id"], payload)
                updated += 1
    return added, updated


# --------------------------------------------------------------------------- main


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="Print the entries; write nothing.")
    ap.add_argument("--day", help="Log only this day (YYYY-MM-DD).")
    args = ap.parse_args()

    if not AUTHORS:
        sys.exit(f"No git author to match. Set \"authors\" in {CONFIG} or git config user.name.")
    today = dt.date.today()
    state = load_state()
    if args.day:
        days = [dt.date.fromisoformat(args.day)]
    else:
        last = dt.date.fromisoformat(state["last_done"]) if state.get("last_done") else today
        start = max(FIRST_DAY, last, today - dt.timedelta(days=MAX_CATCHUP_DAYS))
        days = [start + dt.timedelta(days=i) for i in range((today - start).days + 1)]
        if not days:
            log(f"nothing to do before {FIRST_DAY}")
            return 0

    collected = collect(days, today)
    entries = [e for d in days for e in build_entries(d, collected.get(d, {}))]
    digest = hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()
    log(f"days {days[0]}..{days[-1]}: {len(entries)} project entries")

    if args.dry_run:
        for e in entries:
            print(f"\n{e['day']} {e['at']}  [{e['project']} / {e['status']}]\n{e['title']}\n{e['body']}")
        return 0
    if not entries:
        return 0
    if not args.day and state.get("digest") == digest:
        log("no new work since the last run; diary not opened")
        return 0

    backend, via = open_backend()
    if backend is None:
        msg = f"{len(entries)} entries are waiting. Run `day serve` and unlock, or run `day keyring` once."
        log("diary locked: " + msg)
        notify(msg)
        return 1
    try:
        added, updated = write(backend, entries)
    except Exception as exc:  # noqa: BLE001
        log(f"write failed via {via}: {exc!r}")
        notify(f"Could not write the EOD log: {exc}")
        return 1
    finally:
        backend.close()

    if not args.day:
        STATE.write_text(json.dumps({"last_done": today.isoformat(), "digest": digest}))
    log(f"via {via}: added {added}, updated {updated}")
    if added or updated:
        notify(f"Logged {added} new and {updated} updated work entries.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
