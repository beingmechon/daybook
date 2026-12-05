#!/usr/bin/env bash
# Render packaging/icon.svg into packaging/Daybook.icns.
#
# cairosvg needs Homebrew's libcairo, which is not on the default dyld search
# path, hence DYLD_FALLBACK_LIBRARY_PATH below. Install it with:
#   brew install cairo
set -euo pipefail

cd "$(dirname "$0")/.."

SVG="packaging/icon.svg"
ICONSET="build/Daybook.iconset"
ICNS="packaging/Daybook.icns"

if [ ! -f "$SVG" ]; then
  echo "missing $SVG" >&2
  exit 1
fi

export DYLD_FALLBACK_LIBRARY_PATH="${DYLD_FALLBACK_LIBRARY_PATH:-}:/opt/homebrew/lib:/usr/local/lib"

rm -rf "$ICONSET"
mkdir -p "$ICONSET"

echo "==> rendering PNGs"
uv run python - "$SVG" "$ICONSET" <<'PY'
import sys
import cairosvg

svg, iconset = sys.argv[1], sys.argv[2]

# The names are fixed by iconutil: base size, then the @2x variant at double.
for base in (16, 32, 128, 256, 512):
    for scale, suffix in ((1, ""), (2, "@2x")):
        px = base * scale
        out = f"{iconset}/icon_{base}x{base}{suffix}.png"
        cairosvg.svg2png(url=svg, write_to=out, output_width=px, output_height=px)
        print(f"    {out.split('/')[-1]:<24} {px}px")
PY

echo "==> packing icns"
iconutil --convert icns --output "$ICNS" "$ICONSET"
rm -rf "$ICONSET"

echo
echo "Wrote $ICNS ($(du -h "$ICNS" | cut -f1))"
