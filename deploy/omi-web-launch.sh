#!/bin/sh
# Start this node's search page on loopback, using whichever entry point the installed
# release provides: `omi serve` (preferred, once available) or the separate `omi-web`.
# Used by omi-web.service. Settings come from the environment (/etc/default/omi):
#   OMI_HOME      node directory            (default /var/lib/omi/node)
#   OMI_WEB_PORT  loopback port for Caddy   (default 8090)
#   OMI_WEB_BIND  listen address            (default 127.0.0.1; 0.0.0.0 only inside a container)
# The release prefix is the directory above this script's deploy/ directory.
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
PREFIX="${OMI_PREFIX:-$(dirname "$HERE")}"
HOME_DIR="${OMI_HOME:-/var/lib/omi/node}"
PORT="${OMI_WEB_PORT:-8090}"
BIND="${OMI_WEB_BIND:-127.0.0.1}"

if "$PREFIX/bin/omi" serve --help >/dev/null 2>&1; then
  exec "$PREFIX/bin/omi" --home "$HOME_DIR" serve --bind "$BIND" --port "$PORT"
fi
if [ -x "$PREFIX/bin/omi-web" ]; then
  exec "$PREFIX/bin/omi-web" --home "$HOME_DIR" --bind "$BIND" --port "$PORT"
fi
echo "omi-web-launch: this release ($PREFIX) has no search page (neither 'omi serve' nor bin/omi-web); not starting it" >&2
exit 0
