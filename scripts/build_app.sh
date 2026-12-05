#!/usr/bin/env bash
# Build and sign Daybook.app.
#
# The code signature is load-bearing, not cosmetic: biometry-gated Keychain
# items are refused to unsigned processes, so an unsigned build silently loses
# Touch ID and falls back to the password.
#
#   ./scripts/build_app.sh            ad-hoc signature, fine for this Mac
#   IDENTITY="Developer ID Application: You (TEAMID)" ./scripts/build_app.sh
set -euo pipefail

cd "$(dirname "$0")/.."

APP="dist/Daybook.app"
IDENTITY="${IDENTITY:--}"          # "-" means ad-hoc
ENTITLEMENTS="packaging/entitlements.plist"

echo "==> cleaning"
rm -rf build "$APP"

echo "==> ensuring the environment is in sync"
uv sync --quiet

echo "==> building with PyInstaller"
uv run pyinstaller --noconfirm --clean \
  --distpath dist --workpath build \
  packaging/Daybook.spec

if [ ! -d "$APP" ]; then
  echo "build produced no app bundle" >&2
  exit 1
fi

echo "==> signing (identity: $IDENTITY)"
# Sign nested code first, outermost last, or the outer signature is invalidated.
find "$APP/Contents" \( -name "*.dylib" -o -name "*.so" \) -print0 |
  while IFS= read -r -d '' lib; do
    codesign --force --timestamp=none --sign "$IDENTITY" "$lib" 2>/dev/null || true
  done

# The hardened runtime enforces library validation, which rejects the nested
# libraries PyInstaller ships under an ad-hoc signature: the app then fails to
# launch at all, silently. It is only needed for notarisation, which requires a
# real Developer ID anyway, so enable it only when one is supplied.
# Written without an array: macOS still ships bash 3.2, where expanding an
# empty array under `set -u` is itself an "unbound variable" error.
if [ "$IDENTITY" != "-" ]; then
  echo "    (hardened runtime enabled for Developer ID signing)"
  codesign --force --deep --timestamp=none --options runtime \
    --entitlements "$ENTITLEMENTS" --sign "$IDENTITY" "$APP"
else
  echo "    (ad-hoc: hardened runtime off, or the bundle will not launch)"
  codesign --force --deep --timestamp=none \
    --entitlements "$ENTITLEMENTS" --sign "$IDENTITY" "$APP"
fi

echo "==> verifying"
codesign --verify --deep --strict --verbose=2 "$APP" 2>&1 | tail -3
echo
echo "entitlements now on the bundle:"
codesign -d --entitlements - --xml "$APP" 2>/dev/null |
  plutil -convert xml1 -o - - 2>/dev/null | grep -A2 keychain-access-groups || true

cat <<EOF

Built $APP

  open $APP

An ad-hoc signature is tied to this exact build, so rebuilding invalidates the
Keychain item and Touch ID has to be re-enabled once. Your password and
recovery key are unaffected.
EOF
