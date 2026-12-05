"""The menu bar item.

Uses an SF Symbol as the icon so it renders as a template image: macOS tints
it for a light or dark menu bar, and it stays crisp at any scale factor
without shipping a bitmap.

Everything here touches AppKit, so ``install`` must run on the main thread.
:func:`on_main_thread` is the way to get there from pywebview's worker.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import Any

SYMBOL = "book.closed.fill"
FALLBACK_TITLE = "❖"

# The status item and its delegate must outlive install(), or the item
# vanishes from the menu bar as soon as they are collected.
_keepalive: list[Any] = []


def available() -> bool:
    if sys.platform != "darwin":
        return False
    try:
        import AppKit  # noqa: F401, PLC0415
    except ImportError:
        return False
    return True


def on_main_thread(func: Callable[[], None]) -> None:
    """Run ``func`` on the main run loop.

    pywebview calls its startup hook on a worker thread, and AppKit will
    raise or misbehave if the status item is built there.
    """
    from PyObjCTools import AppHelper

    AppHelper.callAfter(func)


def install(
    *,
    on_quick_log: Callable[[], None],
    on_open: Callable[[], None],
    on_lock: Callable[[], None],
    on_quit: Callable[[], None],
    shortcut_label: str = "",
) -> bool:
    """Add the Daybook item to the menu bar. Must run on the main thread."""
    if not available():
        return False

    import AppKit
    import objc

    class _Target(AppKit.NSObject):
        """Menu action target. Cocoa needs selectors, not Python callables."""

        def initWithActions_(self, actions):
            self = objc.super(_Target, self).init()
            if self is None:
                return None
            self._actions = actions
            return self

        def quickLog_(self, _sender):
            self._actions["quick_log"]()

        def openApp_(self, _sender):
            self._actions["open"]()

        def lockNow_(self, _sender):
            self._actions["lock"]()

        def quitApp_(self, _sender):
            self._actions["quit"]()

    target = _Target.alloc().initWithActions_({
        "quick_log": on_quick_log,
        "open": on_open,
        "lock": on_lock,
        "quit": on_quit,
    })

    bar = AppKit.NSStatusBar.systemStatusBar()
    item = bar.statusItemWithLength_(AppKit.NSVariableStatusItemLength)

    button = item.button()
    image = AppKit.NSImage.imageWithSystemSymbolName_accessibilityDescription_(
        SYMBOL, "Daybook"
    )
    if image is not None:
        image.setTemplate_(True)
        button.setImage_(image)
    else:
        # Pre-Big Sur, or the symbol was renamed. A glyph beats a blank slot.
        button.setTitle_(FALLBACK_TITLE)
    button.setToolTip_("Daybook")

    menu = AppKit.NSMenu.alloc().init()

    quick = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        "Quick Log…", "quickLog:", "d"
    )
    quick.setKeyEquivalentModifierMask_(
        AppKit.NSEventModifierFlagCommand | AppKit.NSEventModifierFlagShift
    )
    quick.setTarget_(target)
    menu.addItem_(quick)

    open_item = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        "Open Daybook", "openApp:", ""
    )
    open_item.setTarget_(target)
    menu.addItem_(open_item)

    menu.addItem_(AppKit.NSMenuItem.separatorItem())

    if shortcut_label:
        hint = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            f"Global shortcut: {shortcut_label}", None, ""
        )
        hint.setEnabled_(False)
        menu.addItem_(hint)
        menu.addItem_(AppKit.NSMenuItem.separatorItem())

    lock_item = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        "Lock Now", "lockNow:", ""
    )
    lock_item.setTarget_(target)
    menu.addItem_(lock_item)

    quit_item = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
        "Quit Daybook", "quitApp:", "q"
    )
    quit_item.setTarget_(target)
    menu.addItem_(quit_item)

    item.setMenu_(menu)
    _keepalive.extend([item, menu, target])
    return True


def set_symbol(name: str) -> None:
    """Swap the menu bar glyph, e.g. to show the diary is locked."""
    if not _keepalive:
        return
    import AppKit

    item = _keepalive[0]
    image = AppKit.NSImage.imageWithSystemSymbolName_accessibilityDescription_(
        name, "Daybook"
    )
    if image is not None:
        image.setTemplate_(True)
        item.button().setImage_(image)
