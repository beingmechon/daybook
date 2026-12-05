"""Native pasteboard access.

The lock screen is handed to pywebview as raw HTML, so it has no secure
origin and ``navigator.clipboard`` does not exist there. Copying has to
happen on the Python side.
"""

from __future__ import annotations

import subprocess
import sys


def copy(text: str) -> None:
    """Put text on the system clipboard."""
    if sys.platform == "darwin":
        try:
            from AppKit import NSPasteboard, NSPasteboardTypeString

            board = NSPasteboard.generalPasteboard()
            board.clearContents()
            if board.setString_forType_(text, NSPasteboardTypeString):
                return
            raise RuntimeError("the pasteboard rejected the string")
        except ImportError:
            # No AppKit (a bare CLI install); pbcopy is always there.
            subprocess.run(["pbcopy"], input=text.encode(), check=True)
            return
    raise RuntimeError("clipboard access is only implemented for macOS")
