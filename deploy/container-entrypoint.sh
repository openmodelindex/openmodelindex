#!/bin/sh
# Entry point of the OMI container image (node/Dockerfile). Runs one node in one container:
# the relay (strfry), the sync loop, the search page and scheduled snapshots.
# Used by deploy/compose/docker-compose.yml; also works with plain `docker run`.
#
# Environment (all optional):
#   OMI_HOME          node directory inside the volume (default /data/node)
#   OMI_NAME          node name for `omi init` on first start (default omi-node)
#   OMI_PEERS         space-separated peer URLs, added on every start (idempotent; a bad
#                     URL is reported and skipped, it does not stop the node)
#   OMI_DOMAIN        public DNS name; sets the relay address shown on the search page
#                     (wss://OMI_DOMAIN) unless OMI_WEB_RELAY_URL is set
#   OMI_WEB_PORT      search page port (default 8090)
#   OMI_WEB_*         search page settings (see node/web/README.md), e.g. OMI_WEB_BRAND
#   OMI_ALLOW_AUTHORS 64-hex pubkeys (space separated): only these authors are accepted, from
#                     peers and from local publishing. `*` accepts every valid author. Unset or
#                     empty leaves policy.conf as it is (so hand edits are never overwritten).
#   OMI_BACKUP_HOURS  hours between snapshots (default 24; 0 disables)
#   OMI_BACKUP_KEEP   snapshots kept (default 14)
#   OMI_BACKUP_FIRST_DELAY  seconds before the first snapshot (default 600)
#
# The relay listens on 0.0.0.0:7777 inside the container. Do not publish that port
# directly; put Caddy in front (the Compose file does). Any arguments are run as an omi
# command instead, e.g. `docker run --rm -v omi-data:/data IMAGE status`.
set -eu

export OMI_HOME="${OMI_HOME:-/data/node}"
export OMI_WEB_PORT="${OMI_WEB_PORT:-8090}"
OMI="/opt/omi/bin/omi --home $OMI_HOME"

if [ ! -f "$OMI_HOME/omi.conf" ]; then
  $OMI init --name "${OMI_NAME:-omi-node}" --bind 0.0.0.0 --port 7777
fi
if [ $# -gt 0 ]; then exec $OMI "$@"; fi

# Admission: a non-empty OMI_ALLOW_AUTHORS sets the allow_authors line of policy.conf.
if [ -n "${OMI_ALLOW_AUTHORS:-}" ]; then
OMI_ALLOW_AUTHORS="$OMI_ALLOW_AUTHORS" OMI_POLICY="$OMI_HOME/policy.conf" python3 - <<'PY'
import os, re, sys
raw = os.environ["OMI_ALLOW_AUTHORS"].strip()
want = [] if raw == "*" else raw.lower().split()
bad = [w for w in want if not re.fullmatch(r"[0-9a-f]{64}", w)]
if bad or not (want or raw == "*"):
    sys.exit("omi: OMI_ALLOW_AUTHORS must be 64-hex public keys, or * for everyone; not valid: %s"
             % " ".join(bad)[:200])
path = os.environ["OMI_POLICY"]
with open(path, encoding="utf-8") as fh:
    lines = fh.read().split("\n")
new = "allow_authors = " + " ".join(want)
old = [l for l in lines if re.match(r"\s*allow_authors\s*=", l)]
if not old:
    sys.exit("omi: policy.conf has no allow_authors line; edit it by hand")
if old[0].split("=", 1)[1].strip() and not want:
    print("omi: WARNING: OMI_ALLOW_AUTHORS=* removes this node's author allow list; every validly "
          "signed record is now accepted", file=sys.stderr)
lines = [new if re.match(r"\s*allow_authors\s*=", l) else l for l in lines]
tmp = path + ".tmp"
with open(tmp, "w", encoding="utf-8") as fh:
    fh.write("\n".join(lines))
os.replace(tmp, path)
print("omi: admission: %s" % ("only %d listed author(s)" % len(want) if want else "every valid author"),
      file=sys.stderr)
PY
fi

for p in ${OMI_PEERS:-}; do
  if [ -n "${OMI_DOMAIN:-}" ] && { [ "$p" = "wss://$OMI_DOMAIN" ] || [ "$p" = "wss://$OMI_DOMAIN/" ]; }; then
    echo "omi: not adding $p as a peer: it is this node" >&2; continue
  fi
  $OMI peer add "$p" || echo "omi: skipping peer '$p' (see the message above)" >&2
done
if [ -z "${OMI_WEB_RELAY_URL:-}" ] && [ -n "${OMI_DOMAIN:-}" ]; then
  export OMI_WEB_RELAY_URL="wss://${OMI_DOMAIN}"
fi

$OMI start
tail -n 0 -F "$OMI_HOME/logs/relay.log" &
TAIL=$!
$OMI sync --loop --quiet &
SYNC=$!
OMI_WEB_BIND=0.0.0.0 sh /opt/omi/deploy/omi-web-launch.sh &
WEB=$!

# Snapshots: the first one shortly after start (so "Download this index" works once the
# first sync is done), then every OMI_BACKUP_HOURS; keep the newest OMI_BACKUP_KEEP.
backups() {
  hours="${OMI_BACKUP_HOURS:-24}"; keep="${OMI_BACKUP_KEEP:-14}"
  case "$hours" in ''|*[!0-9]*) hours=24 ;; esac
  case "$keep" in ''|*[!0-9]*) keep=14 ;; esac
  [ "$hours" -eq 0 ] && return 0
  [ "$keep" -lt 1 ] && keep=1
  first="${OMI_BACKUP_FIRST_DELAY:-600}"
  case "$first" in ''|*[!0-9]*) first=600 ;; esac
  sleep "$first"
  while :; do
    if $OMI export --gzip >/dev/null; then
      ls -1t "$OMI_HOME"/snapshots/omi-snapshot-*.manifest.json 2>/dev/null | tail -n +"$((keep + 1))" |
        while read -r m; do base="${m%.manifest.json}"; rm -f "$m" "$base.jsonl.gz" "$base.jsonl"; done
    else
      echo "omi: scheduled snapshot failed; will retry next interval" >&2
    fi
    sleep "${OMI_BACKUP_TEST_INTERVAL:-$((hours * 3600))}"
  done
}
backups &
BACKUP=$!

stop() {
  kill "$SYNC" "$WEB" "$BACKUP" 2>/dev/null || true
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
