#!/bin/sh
# Local demo of omi-web: a throwaway node with synthetic listings and labels, then the search UI.
#
#   OMI_STRFRY=/path/strfry OMI_NAK=/path/nak sh node/web/demo.sh [--brand node/web/brands/piraitebay.conf]
#
# Environment: DEMO_DIR (default: a new temp dir), RELAY_PORT (18591), WEB_PORT (18580),
# DEMO_NO_SERVE=1 to prepare the node and stop without starting the web server.
# Everything stays on 127.0.0.1. Stop with Ctrl-C; the relay is stopped on exit.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
NODE=$(cd "$HERE/.." && pwd)
DEMO_DIR=${DEMO_DIR:-$(mktemp -d "${TMPDIR:-/tmp}/omi-web-demo.XXXXXX")}
RELAY_PORT=${RELAY_PORT:-18591}
WEB_PORT=${WEB_PORT:-18580}
HOME_DIR="$DEMO_DIR/node"
LABELER="$DEMO_DIR/labeler"
omi() { python3 "$NODE/bin/omi" "$@"; }

echo "demo directory: $DEMO_DIR"
omi --home "$HOME_DIR" init --name omi-demo-node --port "$RELAY_PORT" >/dev/null
omi --home "$HOME_DIR" key new >/dev/null
omi --home "$LABELER" init --name labeler --port "$((RELAY_PORT + 1))" >/dev/null
omi --home "$LABELER" key new >/dev/null
omi --home "$HOME_DIR" start
trap 'omi --home "$HOME_DIR" stop >/dev/null 2>&1 || true' EXIT INT TERM

publish_ids() { omi --home "$HOME_DIR" publish "$1" | sed -n 's/^published \([0-9a-f]\{64\}\).*/\1/p'; }

omi --home "$HOME_DIR" publish "$NODE/examples/listing-torrent.json"
omi --home "$HOME_DIR" publish "$NODE/examples/listing-ipfs.json"
python3 "$HERE/demo_data.py" listings > "$DEMO_DIR/listings.jsonl"
publish_ids "$DEMO_DIR/listings.jsonl" > "$DEMO_DIR/ids.txt"
echo "published $(wc -l < "$DEMO_DIR/ids.txt" | tr -d ' ') synthetic listings"
python3 "$HERE/demo_data.py" author-labels "$DEMO_DIR/ids.txt" > "$DEMO_DIR/author.jsonl"
omi --home "$HOME_DIR" publish "$DEMO_DIR/author.jsonl"
# Third-party labels: signed with a second key, then admitted through normal import.
python3 "$HERE/demo_data.py" third-labels "$DEMO_DIR/ids.txt" > "$DEMO_DIR/third.jsonl"
omi --home "$LABELER" publish --dry-run "$DEMO_DIR/third.jsonl" > "$DEMO_DIR/third-signed.jsonl"
omi --home "$HOME_DIR" import "$DEMO_DIR/third-signed.jsonl"
omi --home "$HOME_DIR" export --gzip >/dev/null
omi --home "$HOME_DIR" status | head -3

if [ "${DEMO_NO_SERVE:-}" = 1 ]; then
  echo "prepared; start the UI with: python3 $NODE/bin/omi-web --home $HOME_DIR --port $WEB_PORT"
  trap - EXIT INT TERM
  echo "relay left running; stop it with: python3 $NODE/bin/omi --home $HOME_DIR stop"
  exit 0
fi
echo "search UI: http://127.0.0.1:$WEB_PORT/"
python3 "$NODE/bin/omi-web" --home "$HOME_DIR" --port "$WEB_PORT" "$@"
