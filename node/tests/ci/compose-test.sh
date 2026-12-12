#!/usr/bin/env bash
# Test deploy/compose/docker-compose.yml end to end with a locally built image.
#
#   docker build -f node/Dockerfile -t omi-node:ci .
#   OMI_IMAGE=omi-node:ci BASE_PORT=17780 bash node/tests/ci/compose-test.sh
#
# Stack A (plain HTTP, OMI_DOMAIN empty): healthy, search page and NIP-11 through Caddy,
# publish + find, restart and persistence, scheduled snapshot shown on /snapshot.
# Stack D (OMI_DOMAIN set): Caddy accepts the domain configuration and redirects HTTP to HTTPS.
# Peering (stack B syncing with stack A through A's Caddy over wss with `tls internal`) runs only
# when the compose file supports OMI_TLS=internal; otherwise it is reported as SKIP.
# Uses only loopback host ports BASE_PORT..BASE_PORT+9. Removes its stacks and volumes at the end.
set -uo pipefail
exec </dev/null
REPO="$(cd "$(dirname "$0")/../../.." && pwd)"
COMPOSE="$REPO/deploy/compose/docker-compose.yml"
export OMI_IMAGE="${OMI_IMAGE:-omi-node:ci}"
BASE_PORT="${BASE_PORT:-17780}"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/omi-compose.XXXXXX")"
PASS=0; FAIL=0; SKIP=0; FAILED=()
check() { if [ "$2" = "$3" ]; then PASS=$((PASS+1)); echo "  PASS $1"; else FAIL=$((FAIL+1)); FAILED+=("$1"); echo "  FAIL $1 (got '$2', want '$3')"; fi; }
skip() { SKIP=$((SKIP+1)); echo "  SKIP $1"; }

# Test-only override: first snapshot after 5 s instead of 10 minutes.
cat > "$WORK/override.yml" <<'EOF'
services:
  omi:
    environment:
      OMI_BACKUP_FIRST_DELAY: "5"
EOF
dc() { local p="$1"; shift; docker compose -p "$p" -f "$COMPOSE" -f "$WORK/override.yml" "$@"; }
cleanup() {
  for p in omia omib omid; do dc "$p" down -v --remove-orphans >/dev/null 2>&1; done
  rm -rf "$WORK"
}
trap cleanup EXIT
# get URL [curl args...] -> body ("ERROR" on failure)
get() { local u="$1"; shift; curl -fsS --max-time 10 "$@" "$u" 2>/dev/null || echo ERROR; }
wait_for() { local t="$1"; shift; local i; for ((i=0; i<t; i++)); do "$@" >/dev/null 2>&1 && { echo yes; return; }; sleep 1; done; echo no; }
healthy() { [ "$(docker inspect --format '{{.State.Health.Status}}' "$(dc "$1" ps -q omi)")" = healthy ]; }
nip11() { get "http://127.0.0.1:$1/" -H 'Accept: application/nostr+json'; }
pub() { python3 "$REPO/node/tests/make_template.py" listing "$2" > "$WORK/tmpl.json"
  dc "$1" exec -T omi sh -c 'omi key show >/dev/null 2>&1 || omi key new >/dev/null; omi publish -' < "$WORK/tmpl.json" 2>&1 |
    sed -n 's/^published \([0-9a-f]*\).*/\1/p'; }
count() { dc "$1" exec -T omi omi status --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["events"])'; }

HA=$BASE_PORT; SA=$((BASE_PORT+1)); HB=$((BASE_PORT+2)); SB=$((BASE_PORT+3)); HD=$((BASE_PORT+4)); SD=$((BASE_PORT+5))
docker compose version
echo "image: $OMI_IMAGE"

echo "== A: plain HTTP stack"
OMI_PEERS= OMI_NAME=omi-ci-a OMI_DOMAIN= OMI_HTTP_PORT=$HA OMI_HTTPS_PORT=$SA dc omia up -d --quiet-pull 2>&1 | tail -n 3
check "omi container becomes healthy" "$(wait_for 120 healthy omia)" yes
check "NIP-11 through Caddy names the node" "$(nip11 $HA | python3 -c 'import json,sys
try: print(json.load(sys.stdin).get("name"))
except Exception: print("ERROR")')" omi-ci-a
check "search page through Caddy" "$(wait_for 60 sh -c "curl -fsS http://127.0.0.1:$HA/ | grep -qi 'search'")" yes
LID="$(pub omia compose-test-listing)"
check "publish inside the container" "$([ -n "$LID" ] && echo yes || echo no)" yes
check "search page finds the listing" "$(wait_for 60 sh -c "curl -fsS 'http://127.0.0.1:$HA/search?q=compose-test-listing' | grep -q compose-test-listing")" yes
check "no Server header on the search page" "$(curl -sSI "http://127.0.0.1:$HA/" | grep -ci '^server:' | tr -d ' ')" 0
check "scheduled snapshot written (OMI_BACKUP_FIRST_DELAY=5)" "$(wait_for 90 sh -c "docker compose -p omia -f '$COMPOSE' exec -T omi sh -c 'ls /data/node/snapshots/*.manifest.json' ")" yes
check "/snapshot page lists it" "$(get "http://127.0.0.1:$HA/snapshot" | grep -c 'omi-snapshot-' | awk '{print ($1>0)?"yes":"no"}')" yes
BEFORE="$(count omia)"
dc omia restart >/dev/null 2>&1
check "healthy again after restart" "$(wait_for 120 healthy omia)" yes
check "events persisted across restart" "$(count omia)" "$BEFORE"
dc omia down >/dev/null 2>&1
OMI_PEERS= OMI_NAME=omi-ci-a OMI_DOMAIN= OMI_HTTP_PORT=$HA OMI_HTTPS_PORT=$SA dc omia up -d >/dev/null 2>&1
check "healthy after down and up (volumes kept)" "$(wait_for 120 healthy omia)" yes
check "events persisted across down/up" "$(count omia)" "$BEFORE"
check "listing still found after down/up" "$(wait_for 60 sh -c "curl -fsS 'http://127.0.0.1:$HA/search?q=compose-test-listing' | grep -q compose-test-listing")" yes

echo "== D: domain mode (OMI_DOMAIN set)"
OMI_PEERS= OMI_NAME=omi-ci-d OMI_DOMAIN=node-d.test OMI_HTTP_PORT=$HD OMI_HTTPS_PORT=$SD dc omid up -d >/dev/null 2>&1
check "Caddy runs with the domain configuration" "$(wait_for 60 sh -c "docker compose -p omid -f '$COMPOSE' logs caddy 2>&1 | grep -q 'serving initial configuration'")" yes
check "HTTP on the domain redirects to HTTPS" "$(curl -sS -o /dev/null -w '%{http_code} %{redirect_url}' -H 'Host: node-d.test' "http://127.0.0.1:$HD/")" "308 https://node-d.test/"
dc omid down -v >/dev/null 2>&1

echo "== B: second stack peering with A over wss (tls internal)"
if grep -q 'OMI_TLS' "$COMPOSE"; then
  dc omia down >/dev/null 2>&1
  OMI_PEERS= OMI_NAME=omi-ci-a OMI_DOMAIN=node-a.test OMI_TLS=internal OMI_HTTP_PORT=$HA OMI_HTTPS_PORT=$SA dc omia up -d >/dev/null 2>&1
  check "A healthy in tls internal mode" "$(wait_for 120 healthy omia)" yes
  CADDY_A="$(dc omia ps -q caddy)"
  docker cp "$CADDY_A:/data/caddy/pki/authorities/local/root.crt" "$WORK/a-root.crt"
  check "A serves NIP-11 over TLS with its internal CA" "$(curl -fsS --max-time 10 --cacert "$WORK/a-root.crt" --resolve node-a.test:$SA:127.0.0.1 -H 'Accept: application/nostr+json' "https://node-a.test:$SA/" | python3 -c 'import json,sys;print(json.load(sys.stdin)["name"])' 2>/dev/null)" omi-ci-a
  NET_A="$(docker inspect --format '{{range $k, $v := .NetworkSettings.Networks}}{{$k}}{{end}}' "$CADDY_A")"
  OMI_PEERS= OMI_NAME=omi-ci-b OMI_DOMAIN= OMI_HTTP_PORT=$HB OMI_HTTPS_PORT=$SB dc omib up -d >/dev/null 2>&1
  check "B healthy" "$(wait_for 120 healthy omib)" yes
  OMI_B="$(dc omib ps -q omi)"
  # B reaches A's Caddy as node-a.test on A's network, and trusts A's internal CA.
  docker network connect "$NET_A" "$OMI_B"
  IP_A="$(docker inspect --format "{{(index .NetworkSettings.Networks \"$NET_A\").IPAddress}}" "$CADDY_A")"
  docker exec -u 0 "$OMI_B" sh -c "echo '$IP_A node-a.test' >> /etc/hosts"
  check "B resolves node-a.test to A's Caddy" "$(docker exec "$OMI_B" python3 -c 'import socket;print(socket.gethostbyname("node-a.test"))')" "$IP_A"
  docker cp "$WORK/a-root.crt" "$OMI_B:/data/node/a-root.crt"
  docker exec -u 0 "$OMI_B" sh -c 'chown omi:omi /data/node/a-root.crt && chmod 644 /data/node/a-root.crt'   # docker cp leaves it root-owned
  dc omib exec -T omi sh -c 'sed -i "s|^ca_file =.*|ca_file = a-root.crt|" /data/node/omi.conf && grep -q "^ca_file = a-root.crt" /data/node/omi.conf && omi peer add wss://node-a.test' >/dev/null 2>&1
  dc omib exec -T omi omi sync > "$WORK/b-sync.log" 2>&1; RC=$?
  cat "$WORK/b-sync.log" | sed 's/^/    /'
  check "B syncs from A through A's Caddy (exit 0)" "$RC" 0
  check "B now holds A's listing" "$(dc omib exec -T omi omi show "$LID" >/dev/null 2>&1 && echo yes || echo no)" yes
else
  skip "peering between two compose stacks: the compose file has no TLS option for a test CA (OMI_TLS=internal), and plain ws:// peers on non-loopback hosts are refused by design"
fi

echo "== RESULT pass=$PASS fail=$FAIL skip=$SKIP"
if [ "$FAIL" -ne 0 ]; then
  printf '  failed: %s\n' "${FAILED[@]}"
  for p in omia omib omid; do dc "$p" logs --tail 40 2>/dev/null; done
  exit 1
fi
