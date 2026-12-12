#!/bin/sh
# Build the installable package: dist/omi-node-<version>.tar.gz plus its SHA-256.
#   sh node/scripts/package.sh [OUTDIR]
set -eu
NODE="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="$(sed -n 's/^VERSION = "\(.*\)"/\1/p' "$NODE/lib/omi_cli.py")"
OUT="${1:-$NODE/dist}"
NAME="omi-node-$VERSION"
STAGE="$(mktemp -d "${TMPDIR:-/tmp}/omi-package.XXXXXX")"
trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$STAGE/$NAME" "$OUT"
( cd "$NODE" && tar cf - bin lib install.sh VERSIONS README.md systemd fixtures examples tests scripts ) | ( cd "$STAGE/$NAME" && tar xf - )
find "$STAGE/$NAME" -name '__pycache__' -type d -prune -exec rm -rf {} +
cp "$NODE/../LICENSE" "$STAGE/$NAME/LICENSE"
( cd "$STAGE" && tar czf "$OUT/$NAME.tar.gz" "$NAME" )
( cd "$OUT" && if command -v sha256sum >/dev/null; then sha256sum "$NAME.tar.gz"; else shasum -a 256 "$NAME.tar.gz"; fi ) > "$OUT/$NAME.tar.gz.sha256"
echo "$OUT/$NAME.tar.gz"
