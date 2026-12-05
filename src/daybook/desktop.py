"""The macOS app: a native window, a lock screen, and the diary behind it.

Runs the FastAPI app on a random loopback port in a background thread and
points a WKWebView at it. The lock screen runs before the diary is unlocked,
and the API server is not even started until a password, recovery key or
fingerprint has produced the master key.
"""

from __future__ import annotations

import socket
import threading
from pathlib import Path
from typing import Any

import webview

from . import clipboard, config, crypto, db, hotkey, menubar, secure, store, unlock
from .tenants import ValidationError

WINDOW_TITLE = "Daybook"
_MIN_WIDTH, _MIN_HEIGHT = 900, 620

QUICK_TITLE = "Quick Log"
QUICK_SIZE = (460, 300)

SYMBOL_UNLOCKED = "book.closed.fill"
SYMBOL_LOCKED = "lock.fill"


def _free_port() -> int:
    """Ask the OS for an unused loopback port."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Bridge:
    """Methods callable from the lock screen's JavaScript.

    Everything here is reachable only from the local window, and the diary
    stays locked until one of the unlock methods succeeds.
    """

    def __init__(self) -> None:
        self.window = None
        self.quick_window = None
        self._last_tenant: str | None = None
        self.session: unlock.Session | None = None
        self.port: int | None = None
        self._server = None
        self._server_started = threading.Event()
        self._stopping = threading.Event()

    # -- state -------------------------------------------------------------- #

    def status(self) -> dict[str, Any]:
        try:
            return {"ok": True, **unlock.status().as_dict()}
        except Exception as exc:  # noqa: BLE001 - surfaced in the lock screen
            return {"ok": False, "error": str(exc)}

    # -- recovery key handling ------------------------------------------------ #

    def copy_text(self, text: str) -> dict[str, Any]:
        try:
            clipboard.copy(text)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"Could not copy: {exc}"}
        return {"ok": True}

    def save_recovery_key(self, recovery: str) -> dict[str, Any]:
        """Write the recovery key to a file the user picks."""
        if self.window is None:
            return {"ok": False, "error": "No window to attach a dialog to."}
        try:
            chosen = self.window.create_file_dialog(
                webview.SAVE_DIALOG,
                save_filename="daybook-recovery-key.txt",
            )
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"Could not open the save dialog: {exc}"}
        if not chosen:
            return {"ok": True, "cancelled": True}

        path = Path(chosen if isinstance(chosen, str) else chosen[0])
        body = (
            "Daybook recovery key\n"
            "====================\n\n"
            f"{recovery}\n\n"
            "This unlocks your diary if you forget your password.\n"
            "It cannot be shown again and cannot be recovered from the diary,\n"
            "because the key itself is what unwraps the stored copy.\n\n"
            "Keep this somewhere you trust. Anyone holding it can read the diary.\n"
            "Issue a fresh one any time with:  day recovery --reset\n"
        )
        try:
            path.write_text(body)
            path.chmod(0o600)
        except OSError as exc:
            return {"ok": False, "error": f"Could not write the file: {exc}"}
        return {"ok": True, "cancelled": False, "path": str(path)}

    # -- unlocking ----------------------------------------------------------- #

    def create(self, password: str, confirm: str) -> dict[str, Any]:
        if password != confirm:
            return {"ok": False, "error": "The two passwords do not match."}
        if len(password) < 8:
            return {"ok": False, "error": "Use at least 8 characters."}
        try:
            session, recovery = unlock.create(password)
        except crypto.CryptoError as exc:
            return {"ok": False, "error": str(exc)}

        self.session = session
        imported = 0
        if unlock.count_plaintext_entries():
            # Carry an existing unencrypted diary across rather than stranding it.
            imported = session.import_plaintext()
        return {"ok": True, "recovery": recovery, "imported": imported}

    def unlock_password(self, password: str) -> dict[str, Any]:
        return self._attempt(lambda: unlock.with_password(password))

    def unlock_recovery(self, recovery: str) -> dict[str, Any]:
        return self._attempt(lambda: unlock.with_recovery_key(recovery))

    def unlock_touch_id(self) -> dict[str, Any]:
        def go() -> unlock.Session:
            return unlock.with_touch_id("unlock your Daybook")

        return self._attempt(go, biometric=True)

    def _attempt(self, opener, *, biometric: bool = False) -> dict[str, Any]:
        try:
            self.session = opener()
        except crypto.BadPassword as exc:
            return {"ok": False, "error": str(exc)}
        except PermissionError:
            return {"ok": False, "error": "Touch ID was cancelled.", "silent": True}
        except LookupError:
            return {"ok": False, "error": "Touch ID is not set up for this diary."}
        except secure.Locked as exc:
            return {"ok": False, "error": str(exc)}
        except crypto.VaultCorrupt as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"Could not unlock: {exc}"}
        return {"ok": True, "biometric": biometric}

    # -- post-unlock --------------------------------------------------------- #

    def enable_touch_id(self) -> dict[str, Any]:
        if self.session is None:
            return {"ok": False, "error": "The diary is locked."}
        try:
            tier = self.session.enable_touch_id()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "tier": tier}

    # -- quick log ------------------------------------------------------------ #

    def quick_status(self) -> dict[str, Any]:
        if self.session is None:
            return {"ok": True, "locked": True}
        try:
            with db.session() as conn:
                tenants = [
                    {"slug": t["slug"], "name": t["name"], "color": t["color"],
                     "prompt": t["prompt"], "fields": t["fields"]}
                    for t in store.list_tenants(conn)
                ]
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "locked": False, "tenants": tenants, "last": self._last_tenant}

    def quick_values(self, tenant: str) -> dict[str, Any]:
        if self.session is None:
            return {"ok": False, "error": "The diary is locked."}
        try:
            with db.session() as conn:
                return {"ok": True, "values": store.field_values(conn, tenant)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def quick_save(self, tenant: str, body: str, minutes: Any,
                   meta: dict[str, Any] | None = None) -> dict[str, Any]:
        if self.session is None:
            return {"ok": False, "error": "The diary is locked."}
        try:
            with db.session() as conn:
                entry = store.add_entry(
                    conn, tenant=tenant, body=body,
                    minutes=int(minutes) if minutes else None,
                    meta=meta or {},
                )
        except (store.NotFound, ValidationError) as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

        self._last_tenant = tenant
        # The main window, if it is showing the diary, should pick this up.
        self._refresh_main_window()
        return {"ok": True, "tenant": entry["tenant"], "id": entry["id"]}

    def quick_close(self) -> dict[str, Any]:
        window, self.quick_window = self.quick_window, None
        if window is not None:
            try:
                window.destroy()
            except Exception:  # noqa: BLE001 - already gone is fine
                pass
        return {"ok": True}

    def _refresh_main_window(self) -> None:
        """Nudge the diary UI so a quick-logged entry appears without a reload."""
        if self.window is None or self.port is None:
            return
        try:
            self.window.evaluate_js(
                "if (typeof refresh === 'function') { refresh(); }"
            )
        except Exception:  # noqa: BLE001 - the window may be on the lock screen
            pass

    def open_quick_log(self) -> None:
        """Show the capture window. Safe to call from the hotkey handler."""
        if self.quick_window is not None:
            try:
                self.quick_window.show()
                return
            except Exception:  # noqa: BLE001 - stale handle, make a new one
                self.quick_window = None

        width, height = QUICK_SIZE
        self.quick_window = webview.create_window(
            QUICK_TITLE,
            html=(config.web_dir() / "quicklog.html").read_text(),
            js_api=self,
            width=width,
            height=height,
            resizable=True,
            on_top=True,
            background_color="#12161B",
        )

    def show_main_window(self) -> None:
        if self.window is not None:
            try:
                self.window.show()
            except Exception:  # noqa: BLE001
                pass

    def lock_now(self) -> None:
        """Close the diary and return the main window to the lock screen."""
        self.quick_close()
        if self.session is not None:
            self.session.close()
            self.session = None
        self.port = None
        self._server_started.clear()
        if self._server is not None:
            self._server.should_exit = True
            self._server = None
        menubar.set_symbol(SYMBOL_LOCKED)
        if self.window is not None:
            try:
                self.window.load_html((config.web_dir() / "lock.html").read_text())
                self.window.show()
            except Exception:  # noqa: BLE001
                pass

    def start(self) -> dict[str, Any]:
        """Boot the API and hand back the URL the window should load."""
        if self.session is None:
            return {"ok": False, "error": "The diary is locked."}
        if self.port is None:
            self.port = _free_port()
            threading.Thread(target=self._serve, daemon=True).start()
            if not self._server_started.wait(timeout=20):
                return {"ok": False, "error": "The diary server did not start."}
        menubar.set_symbol(SYMBOL_UNLOCKED)
        return {"ok": True, "url": f"http://127.0.0.1:{self.port}/?token={config.api_token()}"}

    def _serve(self) -> None:
        import uvicorn

        from .api import create_app

        # uvicorn.Server exposes a `started` flag, which avoids the deprecated
        # @app.on_event("startup") hook just to learn when the port is live.
        config = uvicorn.Config(
            create_app(), host="127.0.0.1", port=self.port, log_level="warning"
        )
        self._server = uvicorn.Server(config)

        def watch() -> None:
            while not self._server.started:
                if self._stopping.wait(0.05):
                    return
            self._server_started.set()

        threading.Thread(target=watch, daemon=True).start()
        self._server.run()

    def shutdown(self) -> None:
        self._stopping.set()
        if self._server is not None:
            self._server.should_exit = True
        if self.session is not None:
            self.session.close()
            self.session = None


def _lock_screen_html() -> str:
    return (config.web_dir() / "lock.html").read_text()


def main(shortcut: str = hotkey.DEFAULT_SHORTCUT) -> None:
    """Entry point for the ``.app`` bundle and ``day app``."""
    bridge = Bridge()
    bridge.window = webview.create_window(
        WINDOW_TITLE,
        html=_lock_screen_html(),
        js_api=bridge,
        width=1180,
        height=780,
        min_size=(_MIN_WIDTH, _MIN_HEIGHT),
        background_color="#12161B",
    )

    def attach_accessories() -> None:
        """Add the menu bar item and the global shortcut.

        Runs on pywebview's worker thread, so both pieces are dispatched to
        the main thread: AppKit and Carbon both require it.
        """
        def build() -> None:
            notes: list[str] = ["main-thread callback fired"]

            label = ""
            try:
                if hotkey.install(shortcut, bridge.open_quick_log):
                    label = hotkey.describe(shortcut)
                    notes.append(f"hotkey    ok       {shortcut} ({label})")
                else:
                    notes.append(f"hotkey    FAILED   {shortcut} is taken by another app")
            except hotkey.HotkeyError as exc:
                notes.append(f"hotkey    FAILED   bad shortcut {shortcut!r}: {exc}")
            except Exception as exc:  # noqa: BLE001
                notes.append(f"hotkey    FAILED   {type(exc).__name__}: {exc}")

            try:
                installed = menubar.install(
                    on_quick_log=bridge.open_quick_log,
                    on_open=bridge.show_main_window,
                    on_lock=bridge.lock_now,
                    on_quit=_quit,
                    shortcut_label=label,
                )
                notes.append(f"menu bar  {'ok' if installed else 'FAILED':<8} "
                             f"{menubar.SYMBOL}")
                menubar.set_symbol(SYMBOL_LOCKED)
            except Exception as exc:  # noqa: BLE001
                notes.append(f"menu bar  FAILED   {exc}")

            _log_startup(notes)

        _log_startup(["startup hook fired on worker thread"])
        try:
            menubar.on_main_thread(build)
        except Exception as exc:  # noqa: BLE001
            _log_startup([f"could not reach the main thread: {exc}"])

    try:
        # private_mode=False keeps the WKWebView's local storage between
        # launches, so the UI remembers the tenant you were last looking at.
        webview.start(attach_accessories, private_mode=False)
    finally:
        bridge.shutdown()


def _log_startup(notes: list[str]) -> None:
    """Record what the app managed to attach, for troubleshooting.

    A global shortcut can be silently stolen by another app, and a menu bar
    item can fail to appear; neither surfaces an error the user would see, so
    the answer goes somewhere they can look.
    """
    from datetime import datetime

    try:
        path = config.data_dir() / "app.log"
        stamp = datetime.now().isoformat(timespec="seconds")
        with path.open("a") as handle:
            handle.write(f"\n[{stamp}] startup\n")
            for note in notes:
                handle.write(f"  {note}\n")
    except OSError:
        pass
    for note in notes:
        print(f"daybook: {note}")


def _quit() -> None:
    """Tear down the GUI, letting main()'s finally block re-encrypt and unlock."""
    webview.windows[:] = []
    try:
        import AppKit

        AppKit.NSApplication.sharedApplication().terminate_(None)
    except Exception:  # noqa: BLE001
        raise SystemExit(0) from None


if __name__ == "__main__":  # pragma: no cover
    main()
