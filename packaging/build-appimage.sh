#!/usr/bin/env bash
# Build dist/LowerFloor-<version>-x86_64.AppImage.
#
# Needs: uv, and appimagetool (downloaded automatically if not on PATH).
# Build on the oldest Linux you want to support: the AppImage runs on distros
# with the same or newer glibc. GitHub Actions builds on Ubuntu 22.04.
set -euo pipefail
cd "$(dirname "$0")/.."

# Version in the file name: $LOWERFLOOR_VERSION if set (CI sets it from the
# release tag, e.g. v0.3.0 -> 0.3.0), otherwise the version in pyproject.toml.
VERSION="${LOWERFLOOR_VERSION:-}"
VERSION="${VERSION#v}"
if [ -z "$VERSION" ]; then
  VERSION=$(uv run python -c "import importlib.metadata as m; print(m.version('lowerfloor'))")
fi
VERSION="${VERSION//[^A-Za-z0-9._+-]/-}"  # keep the file name safe
BUILD=build/appimage
APPDIR=$BUILD/LowerFloor.AppDir
rm -rf "$BUILD" dist/LowerFloor-*.AppImage
mkdir -p "$APPDIR/usr/bin" dist

echo "==> Freezing the app with PyInstaller"
uv sync --frozen
uv run --with pyinstaller pyinstaller --noconfirm --clean --windowed \
    --name lowerfloor \
    --distpath "$BUILD/dist" --workpath "$BUILD/work" --specpath "$BUILD" \
    --collect-submodules lowerfloor \
    --collect-data lowerfloor \
    --collect-submodules keyring.backends \
    packaging/entry.py

echo "==> Assembling AppDir"
cp -a "$BUILD/dist/lowerfloor/." "$APPDIR/usr/bin/"
cp packaging/lowerfloor.desktop "$APPDIR/"
QT_QPA_PLATFORM=offscreen uv run python packaging/make_icon.py "$APPDIR/lowerfloor.png"
cat > "$APPDIR/AppRun" <<'RUN'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/bin/lowerfloor" "$@"
RUN
chmod +x "$APPDIR/AppRun"

TOOL=$(command -v appimagetool || true)
if [ -z "$TOOL" ]; then
    TOOL=$BUILD/appimagetool
    echo "==> Downloading appimagetool"
    curl -fsSL -o "$TOOL" \
        https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
    chmod +x "$TOOL"
fi

echo "==> Packing AppImage"
OUT="dist/LowerFloor-$VERSION-x86_64.AppImage"
ARCH=x86_64 "$TOOL" --appimage-extract-and-run --no-appstream "$APPDIR" "$OUT"
echo "Built $OUT ($(du -h "$OUT" | cut -f1))"
