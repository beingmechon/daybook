# PyInstaller spec for Daybook.app.
#
# Built by scripts/build_app.sh, which signs the result afterwards. The
# signature matters: biometry-gated Keychain items are refused to unsigned
# processes, so an unsigned bundle silently loses Touch ID.

import os
import sys

from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

hiddenimports = [
    # uvicorn and pydantic reach for these dynamically, so the dependency
    # graph alone does not find them.
    *collect_submodules("uvicorn"),
    *collect_submodules("pydantic"),
    "anyio._backends._asyncio",
    "LocalAuthentication",
    "Security",
    # AppKit for the menu bar item, and the pyobjc glue the callbacks use.
    "AppKit",
    "PyObjCTools.AppHelper",
]

a = Analysis(
    [os.path.join(ROOT, "packaging", "launcher.py")],
    pathex=[os.path.join(ROOT, "src")],
    binaries=[],
    # The web UI is loaded from disk at runtime, so it has to ride along.
    datas=[(os.path.join(ROOT, "src", "daybook", "web"), "daybook/web")],
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "pytest", "PyInstaller"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Daybook",
    debug=False,
    strip=False,
    upx=False,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Daybook",
)

app = BUNDLE(
    coll,
    name="Daybook.app",
    icon=os.path.join(ROOT, "packaging", "Daybook.icns"),
    bundle_identifier="com.bharanishraj.daybook",
    version="0.1.0",
    info_plist={
        "CFBundleName": "Daybook",
        "CFBundleDisplayName": "Daybook",
        "CFBundleShortVersionString": "0.1.0",
        "CFBundleVersion": "0.1.0",
        "LSMinimumSystemVersion": "13.0",
        "NSHighResolutionCapable": True,
        # Shown in the Touch ID sheet. The key is named for Face ID for
        # historical reasons; macOS uses it for Touch ID too.
        "NSFaceIDUsageDescription": "Daybook uses Touch ID to unlock your diary.",
        "LSApplicationCategoryType": "public.app-category.productivity",
        # The app talks only to its own loopback server.
        "NSAppTransportSecurity": {
            "NSAllowsLocalNetworking": True,
        },
        # A diary window, not a menu bar agent: keep the Dock icon so the
        # window can be brought back after it is closed.
        "LSUIElement": False,
    },
)
