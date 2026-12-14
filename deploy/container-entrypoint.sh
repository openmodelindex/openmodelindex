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
#   OMI_INGEST        automatic catalog import (`omi ingest run` on a schedule): off (default),
#                     publish (publish every record that meets the objective admission rules of
#                     catalog/ADMISSION.md; missing evidence is retried automatically) or review
#                     (a dry run of the same rules; never publishes). Any other value is reported
#                     and treated as off.
#   OMI_INGEST_SOURCES       space-separated sources to check (default "6529 openface")
#   OMI_INGEST_AUTO_PUBLISH  empty or "all" (default): every enabled source whose collection terms
#                     are resolved publishes in publish mode; a list limits it; "none" publishes
#                     approved items only. pirateface never publishes on its own
#   OMI_INGEST_HOURS  hours between import runs (default 1; 0 disables); each wait gets a random
#                     extra of up to 10% so nodes do not all ask the sources at the same moment
#   OMI_INGEST_FIRST_DELAY  seconds before the first run (default 900, plus the random extra)
#   OMI_INGEST_TEST_INTERVAL  seconds between runs, overriding OMI_INGEST_HOURS (tests only)
#   OMI_INGEST_OFFLINE  1: runs use only source data already in the import cache, no network
#                     (tests and machines without internet access)
#   With OMI_INGEST=publish and no author key, one is created once (`omi key new`) in
#   $OMI_HOME/keys/author.key on the data volume; an existing key is never replaced. Snapshots
#   hold only public events, never the key: back that file up yourself.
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
# Publish mode signs with the node's author key: create it once if the node has none.
if [ "${OMI_INGEST:-off}" = publish ] && [ ! -e "$OMI_HOME/keys/author.key" ]; then
  if $OMI key new >/dev/null; then
    pk="$($OMI key show 2>/dev/null || true)"
    np="$(python3 - "$pk" <<'PY'
import sys
CH = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
def polymod(v):
    g = [0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3]
    c = 1
    for x in v:
        b = c >> 25
        c = (c & 0x1ffffff) << 5 ^ x
        for i in range(5):
            c ^= g[i] if (b >> i) & 1 else 0
    return c
try:
    data, acc, bits = [], 0, 0
    for byte in bytes.fromhex(sys.argv[1]):
        acc, bits = acc << 8 | byte, bits + 8
        while bits >= 5:
            bits -= 5
            data.append(acc >> bits & 31)
    if bits:
        data.append(acc << (5 - bits) & 31)
    hrp = "npub"
    v = [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp] + data
    m = polymod(v + [0] * 6) ^ 1
    print(hrp + "1" + "".join(CH[d] for d in data + [m >> 5 * (5 - i) & 31 for i in range(6)]))
except ValueError:
    print(sys.argv[1])
PY
)"
    echo "omi: created this node's author key for publish mode: $np. Back up $OMI_HOME/keys/author.key (on the omi-data volume); snapshots do not include it, and records signed with it can only be corrected or withdrawn with it" >&2
  else
    echo "omi: WARNING: could not create an author key; publish-mode import runs will fail until one exists (omi key new)" >&2
  fi
fi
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

# Automatic catalog import: off unless OMI_INGEST is review or publish. Each run is one
# `omi ingest run`, which reads its mode and sources from the OMI_INGEST* variables. A failed
# run is logged and retried at the next interval; it never stops the container.
rand_upto() {  # random whole number from 0 to $1
  [ "$1" -gt 0 ] || { echo 0; return; }
  r="$(od -An -N2 -tu2 /dev/urandom 2>/dev/null | tr -d ' ')"
  case "$r" in ''|*[!0-9]*) r=0 ;; esac
  echo $(( r % ($1 + 1) ))
}
ingest() {
  mode="${OMI_INGEST:-off}"
  case "$mode" in
    off|"") return 0 ;;
    review|publish) ;;
    *) echo "omi: WARNING: OMI_INGEST='$mode' is not off, review or publish; automatic catalog import stays off" >&2
       return 0 ;;
  esac
  hours="${OMI_INGEST_HOURS:-1}"
  case "$hours" in ''|*[!0-9]*) echo "omi: OMI_INGEST_HOURS='$hours' is not a whole number; using 1" >&2; hours=1 ;; esac
  if [ "$hours" -eq 0 ]; then
    echo "omi: OMI_INGEST_HOURS=0: automatic catalog import is off" >&2; return 0
  fi
  interval="${OMI_INGEST_TEST_INTERVAL:-$((hours * 3600))}"
  case "$interval" in ''|*[!0-9]*|0) interval=$((hours * 3600)) ;; esac
  first="${OMI_INGEST_FIRST_DELAY:-900}"
  case "$first" in ''|*[!0-9]*) first=900 ;; esac
  offline=""
  case "${OMI_INGEST_OFFLINE:-}" in 1|true|yes) offline="--offline" ;; esac
  echo "omi: automatic catalog import on ($mode mode${offline:+, offline}), every ${interval}s, sources: ${OMI_INGEST_SOURCES:-6529 openface}" >&2
  # Stopping (`docker compose stop`, SIGTERM): the run in progress gets SIGTERM, saves its work
  # (finished sources, caches, staged batches) and exits within OMI_STOP_TIMEOUT seconds; this
  # loop then ends. Waits run in the background so the signal is handled at once.
  child=""; stopping=""
  trap 'stopping=1; [ -z "$child" ] || kill -TERM "$child" 2>/dev/null || true' TERM
  pause() {
    sleep "$1" & child=$!
    [ -z "$stopping" ] || kill -TERM "$child" 2>/dev/null || true   # TERM before child was set
    wait "$child" 2>/dev/null || true; child=""
  }
  pause $((first + $(rand_upto $((interval / 10)))))
  while [ -z "$stopping" ]; do
    rc=0
    $OMI ingest run $offline &
    child=$!
    [ -z "$stopping" ] || kill -TERM "$child" 2>/dev/null || true
    wait "$child" || rc=$?
    if [ -n "$stopping" ]; then
      rc=0; wait "$child" 2>/dev/null || rc=$?   # the first wait returned early for the signal
    fi
    child=""
    case "$rc" in
      0) ;;
      3) echo "omi: catalog import skipped: another run is in progress" >&2 ;;
      130|143) echo "omi: catalog import stopped; completed work is saved and the next run continues" >&2 ;;
      *) echo "omi: catalog import failed (exit $rc); will retry next interval (details: omi ingest status)" >&2 ;;
    esac
    [ -z "$stopping" ] || break
    pause $((interval + $(rand_upto $((interval / 10)))))
  done
}
ingest &
INGEST=$!

stop() {
  kill "$SYNC" "$WEB" "$BACKUP" "$INGEST" 2>/dev/null || true
  # An import run in progress saves its work before the relay stops (it exits within
  # OMI_STOP_TIMEOUT seconds, default 20, inside the Compose stop grace period of 30 s).
  wait "$INGEST" 2>/dev/null || true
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
