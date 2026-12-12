#!/bin/sh
# Entry point of the OMI container image (node/Dockerfile). Runs one node in one container:
# the relay (strfry), the sync loop and, if the release has one, the search page.
#
# Environment:
#   OMI_HOME       node directory inside the volume (default /data/node)
#   OMI_NAME       node name for `omi init` on first start (default omi-node)
#   OMI_PEERS      space-separated wss:// peer URLs, added on every start (idempotent)
#   OMI_WEB_PORT   search page port (default 8090)
#
# The relay listens on 0.0.0.0:7777 inside the container. Publish it only on the host's
# loopback (docker run -p 127.0.0.1:7777:7777) and put Caddy in front (deploy/Caddyfile).
# Any arguments are run as an omi command instead, e.g. `docker run ... status`.
set -eu

export OMI_HOME="${OMI_HOME:-/data/node}"
export OMI_WEB_PORT="${OMI_WEB_PORT:-8090}"
OMI="/opt/omi/bin/omi --home $OMI_HOME"

if [ ! -f "$OMI_HOME/omi.conf" ]; then
  $OMI init --name "${OMI_NAME:-omi-node}" --bind 0.0.0.0 --port 7777
fi
if [ $# -gt 0 ]; then exec $OMI "$@"; fi
for p in ${OMI_PEERS:-}; do $OMI peer add "$p"; done

$OMI start
tail -n 0 -F "$OMI_HOME/logs/relay.log" &
TAIL=$!
$OMI sync --loop --quiet &
SYNC=$!
OMI_WEB_BIND=0.0.0.0 sh /opt/omi/deploy/omi-web-launch.sh &
WEB=$!

stop() {
  kill "$SYNC" "$WEB" 2>/dev/null || true
  $OMI stop || true
  kill "$TAIL" 2>/dev/null || true
  exit "${1:-0}"
}
trap 'stop 0' TERM INT
# Exit (and let the container restart policy act) if the relay or sync loop dies.
while kill -0 "$SYNC" 2>/dev/null && $OMI status --json 2>/dev/null | grep -q '"running": true'; do
  sleep 15 &
  wait $! || true
done
echo "omi: relay or sync loop stopped; exiting" >&2
stop 1
