#!/usr/bin/env bash
# Test deploy/compose/docker-compose.yml end to end with a locally built image.
#
#   docker build -f node/Dockerfile -t omi-node:ci .
#   OMI_IMAGE=omi-node:ci BASE_PORT=17780 bash node/tests/ci/compose-test.sh
#
# Stack A (plain HTTP, OMI_DOMAIN empty): healthy, search page and NIP-11 through Caddy,
# publish + find, restart and persistence, scheduled snapshot shown on /snapshot. Then automatic
# catalog import: the import cache is seeded from the offline test fixtures (one review run inside
# the container, node/tests/ci/ingest-seed.py), the stack is recreated with OMI_INGEST=review,
# OMI_INGEST_OFFLINE=1, the piraitebay brand and donation addresses, and the scheduled run, the
# unchanged signing key, events, wordmark and /support page are checked. Nothing is published and
# nothing is fetched from the network. Then progress and stopping: `docker compose exec -T` (plain
# progress lines on stderr, pure JSON on stdout), `exec` with a pseudo-terminal from `script`
# (one updating progress line; Ctrl+C typed into it stops the run with exit 130), SIGINT sent to
# the docker CLI of an `exec -T` run, the run lock against a second run, and `docker compose stop`
# while the scheduled run is in progress (slowed down with OMI_TEST_SLOW and node/tests/slow_hook): it stops within
# the grace period and the next start continues cleanly.
# Stack D (OMI_DOMAIN set): Caddy accepts the domain configuration and redirects HTTP to HTTPS.
# Then a fresh stack D in publish mode: the author key is created once and kept across a restart.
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

# Test-only override: first snapshot after 5 s instead of 10 minutes; catalog import (when
# OMI_INGEST is set) first after 5 s, then every 20 s, from the import cache only (no network).
cat > "$WORK/override.yml" <<'EOF'
services:
  omi:
    environment:
      OMI_BACKUP_FIRST_DELAY: "5"
      OMI_INGEST_FIRST_DELAY: "5"
      OMI_INGEST_TEST_INTERVAL: "20"
      OMI_INGEST_OFFLINE: "1"
      OMI_INGEST_SOURCES: "6529 openface"
      # Test-only slowdown: node/tests/slow_hook (mounted below) reads OMI_TEST_SLOW; omi itself has no such setting.
      OMI_TEST_SLOW: "${OMI_TEST_SLOW:-}"
      PYTHONPATH: /opt/omi-test-hook
    volumes:
      - REPO_SLOW_HOOK:/opt/omi-test-hook:ro
EOF
sed -i.bak "s#REPO_SLOW_HOOK#$REPO/node/tests/slow_hook#" "$WORK/override.yml" && rm -f "$WORK/override.yml.bak"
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
keysum() { dc "$1" exec -T omi sha256sum /data/node/keys/author.key | cut -d' ' -f1; }
# ingest_runs STACK -> "<runs> <newest ok> <listings published by all runs> <mode> <queue size>"
ingest_runs() { dc "$1" exec -T omi omi ingest status --json | python3 -c 'import json,sys
d = json.load(sys.stdin); r = d["runs"]
print(len(r), bool(r and r[0]["ok"]), sum((x.get("counts") or {}).get("published_listings") or 0 for x in r),
      d["settings"].get("mode"), d["queue"]["size"])' 2>/dev/null || echo ERROR; }
scheduled_run_done() { set -- $(ingest_runs omia); [ "${1:-0}" -ge 2 ] && [ "${2:-}" = True ]; }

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

echo "== A: automatic catalog import (review mode, offline fixtures); settings kept across a recreate"
BTC=bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4
OMI_A="$(dc omia ps -q omi)"
docker exec -u 0 "$OMI_A" sh -c 'rm -rf /data/ci-ingest && mkdir -p /data/ci-ingest/fixtures'
docker cp "$REPO/node/tests/test_ingest.py" "$OMI_A:/data/ci-ingest/test_ingest.py"
docker cp "$REPO/node/tests/ci/ingest-seed.py" "$OMI_A:/data/ci-ingest/ingest-seed.py"
docker cp "$REPO/node/tests/fixtures/ingest" "$OMI_A:/data/ci-ingest/fixtures/ingest"
docker exec -u 0 "$OMI_A" chmod -R a+rX /data/ci-ingest
SEED="$(dc omia exec -T omi python3 /data/ci-ingest/ingest-seed.py /data/node /data/ci-ingest 2>&1 | tail -n 1)"
echo "    seed: $SEED"
check "fixture review run fills the import cache, publishes nothing" "$(printf '%s' "$SEED" | python3 -c 'import json,sys
try: d = json.loads(sys.stdin.read()); print(d["ok"] is True and d["counts"]["published_listings"] == 0)
except Exception: print("ERROR")')" True
KEY_BEFORE="$(keysum omia)"
BEFORE="$(count omia)"
check "signing key exists before the recreate" "$([ ${#KEY_BEFORE} -eq 64 ] && echo yes || echo no)" yes
OMI_PEERS= OMI_NAME=omi-ci-a OMI_DOMAIN= OMI_HTTP_PORT=$HA OMI_HTTPS_PORT=$SA OMI_WEB_BRAND=piraitebay \
  OMI_WEB_DONATE_ENABLED=true OMI_WEB_DONATE_ADDRESSES="Bitcoin | Bitcoin | $BTC" OMI_INGEST=review \
  dc omia up -d --force-recreate >/dev/null 2>&1
check "healthy after recreate with OMI_INGEST=review" "$(wait_for 120 healthy omia)" yes
check "scheduler announces review mode, offline" "$(wait_for 60 sh -c "docker compose -p omia -f '$COMPOSE' logs omi 2>&1 | grep -q 'automatic catalog import on (review mode, offline)'")" yes
check "scheduled run completed (omi ingest status --json)" "$(wait_for 120 scheduled_run_done)" yes
set -- $(ingest_runs omia)
check "status shows review mode" "${4:-}" review
check "review queue holds the fixture items" "$([ "${5:-0}" -gt 0 ] && echo yes || echo no)" yes
check "review runs published nothing (run summaries)" "${3:-}" 0
check "review runs published nothing (event count)" "$(count omia)" "$BEFORE"
check "no scheduled run failed" "$(docker compose -p omia -f "$COMPOSE" logs omi 2>&1 | grep -c 'catalog import failed' | tr -d ' ')" 0
check "signing key unchanged across the recreate" "$(keysum omia)" "$KEY_BEFORE"
check "listing still found after the recreate" "$(wait_for 60 sh -c "curl -fsS 'http://127.0.0.1:$HA/search?q=compose-test-listing' | grep -q compose-test-listing")" yes
check "wordmark renders for OMI_WEB_BRAND=piraitebay" "$(get "http://127.0.0.1:$HA/" | grep -c 'class="wordmark"' | awk '{print ($1>0)?"yes":"no"}')" yes
check "wordmark SVG served" "$(curl -fsS -o /dev/null -w '%{content_type}' "http://127.0.0.1:$HA/static/piraitebay-wordmark.svg" 2>/dev/null | cut -d';' -f1)" image/svg+xml
check "donation address from env on /support" "$(get "http://127.0.0.1:$HA/support" | grep -c "$BTC" | awk '{print ($1>0)?"yes":"no"}')" yes
check "review queue not on the public pages" "$(get "http://127.0.0.1:$HA/search?q=acme" | grep -ci 'review queue' | tr -d ' ')" 0

echo "== A: progress on stderr, stopping with Ctrl+C or SIGTERM, one run at a time"
# --wait: the scheduled run (every 20 s, under a second each) may hold the lock for a moment.
RUNARGS="omi ingest run --mode review --offline --wait"
DCX="docker compose -p omia -f $COMPOSE -f $WORK/override.yml exec"
has() { python3 -c 'import sys; print("yes" if sys.argv[2].encode() in open(sys.argv[1], "rb").read() else "no")' "$@"; }
# shellcheck disable=SC2086
dc omia exec -T omi $RUNARGS --json > "$WORK/run.out" 2> "$WORK/run.err"; RC=$?
check "exec -T: run exits 0" "$RC" 0
check "exec -T: stdout is one JSON document" "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["ok"])' "$WORK/run.out" 2>/dev/null || echo ERROR)" True
check "exec -T: timestamped progress lines on stderr" "$(grep -cE '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}Z omi ingest run: source 6529, classify' "$WORK/run.err" | awk '{print ($1>0)?"yes":"no"}')" yes
check "exec -T: final summary on stderr" "$(grep -c 'omi ingest run: done' "$WORK/run.err" | awk '{print ($1>0)?"yes":"no"}')" yes
check "exec -T: no carriage returns without a terminal" "$(has "$WORK/run.err" $'\r')" no
if command -v script >/dev/null && command -v timeout >/dev/null; then
  script -qec "$DCX -e OMI_TEST_SLOW=0.2 omi $RUNARGS" /dev/null > "$WORK/tty.out" 2>&1; RC=$?
  check "exec with a terminal: run exits 0" "$RC" 0
  check "exec with a terminal: one progress line, redrawn in place" "$(has "$WORK/tty.out" $'\r\033[2Komi ingest run: source 6529')" yes
  check "exec with a terminal: per-source summary" "$(has "$WORK/tty.out" 'omi ingest run: source 6529 done in')" yes
  # Ctrl+C typed into the terminal: docker passes it to the container's terminal, which sends SIGINT.
  { sleep 8; printf '\003'; } | script -qec "$DCX -e OMI_TEST_SLOW=2 omi $RUNARGS" /dev/null > "$WORK/ttyint.out" 2>&1
  RC=${PIPESTATUS[1]}
  check "Ctrl+C in an exec terminal: exit 130" "$RC" 130
  check "Ctrl+C in an exec terminal: Stopped message" "$(has "$WORK/ttyint.out" 'Stopped. ')" yes
  check "Ctrl+C in an exec terminal: run summary says stopped" "$(dc omia exec -T omi omi ingest status --json | python3 -c 'import json,sys; print(any(r.get("stopped") == "SIGINT" for r in json.load(sys.stdin)["runs"]))' 2>/dev/null)" True
  # SIGINT to the docker CLI of an exec -T run (what Ctrl+C does in a terminal without -t).
  # shellcheck disable=SC2086
  timeout --preserve-status -s INT 8 $DCX -T -e OMI_TEST_SLOW=2 omi $RUNARGS > "$WORK/int.out" 2> "$WORK/int.err"; RC=$?
  if grep -q '^Stopped\. ' "$WORK/int.err"; then
    check "exec -T: SIGINT to the docker CLI stops the run (exit 130)" "$RC" 130
    check "exec -T: the run announced the stop on stderr" "$(grep -c 'SIGINT received: stopping after the current step' "$WORK/int.err" | awk '{print ($1>0)?"yes":"no"}')" yes
  else
    skip "exec -T: this Docker version does not forward SIGINT to the process in the container (docker CLI exit $RC); docs/operator-guide.md says to use omi ingest stop"
    check "omi ingest stop stops the run the interrupted exec -T left behind" "$(dc omia exec -T omi omi ingest stop --timeout 60 2>&1 | tail -n 1)" stopped
  fi
else
  skip "pseudo-terminal and SIGINT checks: script(1) or timeout(1) is not installed"
fi

# The scheduled run, slowed down (5 s at every safe point, about a minute in all), is in progress:
# a second run is refused, and docker compose stop (SIGTERM) ends it within the grace period with
# its work saved.
OMI_PEERS= OMI_NAME=omi-ci-a OMI_DOMAIN= OMI_HTTP_PORT=$HA OMI_HTTPS_PORT=$SA OMI_WEB_BRAND=piraitebay \
  OMI_WEB_DONATE_ENABLED=true OMI_WEB_DONATE_ADDRESSES="Bitcoin | Bitcoin | $BTC" OMI_INGEST=review OMI_TEST_SLOW=5 \
  dc omia up -d --force-recreate >/dev/null 2>&1
lock_held() { dc omia exec -T omi python3 -c 'import fcntl, os, sys
fd = os.open("/data/node/ingest/lock", os.O_RDWR)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    sys.exit(0)
sys.exit(1)'; }
check "the scheduled run starts (it holds the run lock)" "$(wait_for 90 lock_held)" yes
loop_running() { docker compose -p omia -f "$COMPOSE" logs omi 2>&1 | grep -q 'omi ingest run: source 6529'; }
check "the scheduled run reports progress in the container log" "$(wait_for 30 loop_running)" yes
dc omia exec -T omi omi ingest run --mode review --offline > /dev/null 2> "$WORK/lock.err"; RC=$?
check "a second run while the scheduled one is in progress exits 3" "$RC" 3
check "and says which run holds the lock" "$(grep -c 'another ingest run is in progress (pid' "$WORK/lock.err" | awk '{print ($1>0)?"yes":"no"}')" yes
T0=$(date +%s)
dc omia stop omi >/dev/null 2>&1
T1=$(date +%s)
echo "    docker compose stop took $((T1 - T0)) s"
check "docker compose stop ends the running import within the grace period (30 s)" "$([ $((T1 - T0)) -lt 30 ] && echo yes || echo no)" yes
check "the container exited by itself (exit code 0, not killed)" "$(docker inspect --format '{{.State.ExitCode}}' "$(dc omia ps -aq omi)")" 0
check "the scheduled run saved its work and stopped" "$(docker compose -p omia -f "$COMPOSE" logs omi 2>&1 | grep -c 'catalog import stopped; completed work is saved' | awk '{print ($1>0)?"yes":"no"}')" yes
check "the run printed the Stopped message" "$(docker compose -p omia -f "$COMPOSE" logs omi 2>&1 | grep -c 'Stopped\. .* saved; run again to continue' | awk '{print ($1>0)?"yes":"no"}')" yes
OMI_PEERS= OMI_NAME=omi-ci-a OMI_DOMAIN= OMI_HTTP_PORT=$HA OMI_HTTPS_PORT=$SA OMI_WEB_BRAND=piraitebay \
  OMI_WEB_DONATE_ENABLED=true OMI_WEB_DONATE_ADDRESSES="Bitcoin | Bitcoin | $BTC" OMI_INGEST=review \
  dc omia up -d --force-recreate >/dev/null 2>&1
check "healthy after the stop" "$(wait_for 120 healthy omia)" yes
check "import state files are whole JSON after the stop" "$(dc omia exec -T omi python3 -c 'import json
for f in ("state.json", "queue.json"): json.load(open("/data/node/ingest/" + f))
print("ok")' 2>&1)" ok
check "the stopped run is recorded (omi ingest status)" "$(dc omia exec -T omi omi ingest status --json | python3 -c 'import json,sys; print(any(r.get("stopped") == "SIGTERM" for r in json.load(sys.stdin)["runs"]))' 2>/dev/null)" True
newest_ok() { set -- $(ingest_runs omia); [ "${2:-}" = True ]; }
check "the next scheduled run succeeds (no stale lock, state consistent)" "$(wait_for 120 newest_ok)" yes
check "no scheduled run failed after the stop" "$(docker compose -p omia -f "$COMPOSE" logs omi 2>&1 | grep -c 'catalog import failed' | tr -d ' ')" 0

echo "== D: domain mode (OMI_DOMAIN set)"
OMI_PEERS= OMI_NAME=omi-ci-d OMI_DOMAIN=node-d.test OMI_HTTP_PORT=$HD OMI_HTTPS_PORT=$SD OMI_INGEST=sometimes dc omid up -d >/dev/null 2>&1
check "unknown OMI_INGEST value is reported and treated as off" "$(wait_for 60 sh -c "docker compose -p omid -f '$COMPOSE' logs omi 2>&1 | grep -q \"OMI_INGEST='sometimes' is not off, review or publish\"")" yes
check "Caddy runs with the domain configuration" "$(wait_for 60 sh -c "docker compose -p omid -f '$COMPOSE' logs caddy 2>&1 | grep -q 'serving initial configuration'")" yes
check "HTTP on the domain redirects to HTTPS" "$(curl -sS -o /dev/null -w '%{http_code} %{redirect_url}' -H 'Host: node-d.test' "http://127.0.0.1:$HD/")" "308 https://node-d.test/"
check "import off: no author key is created" "$(dc omid exec -T omi sh -c 'test -e /data/node/keys/author.key && echo yes || echo no' 2>/dev/null)" no
dc omid down -v >/dev/null 2>&1

echo "== D: publish mode on a fresh volume creates the author key once"
OMI_PEERS= OMI_NAME=omi-ci-d OMI_DOMAIN= OMI_HTTP_PORT=$HD OMI_HTTPS_PORT=$SD OMI_INGEST=publish dc omid up -d >/dev/null 2>&1
check "publish mode: author key created, npub logged" "$(wait_for 60 sh -c "docker compose -p omid -f '$COMPOSE' logs omi 2>&1 | grep -q \"created this node's author key for publish mode: npub1\"")" yes
check "publish mode: key file is private (600)" "$(dc omid exec -T omi stat -c %a /data/node/keys/author.key 2>/dev/null)" 600
PK_D="$(dc omid exec -T omi omi key show 2>/dev/null)"
OMI_PEERS= OMI_NAME=omi-ci-d OMI_DOMAIN= OMI_HTTP_PORT=$HD OMI_HTTPS_PORT=$SD OMI_INGEST=publish dc omid up -d --force-recreate >/dev/null 2>&1
check "publish mode: a restart keeps the same author key" "$(wait_for 60 sh -c "[ \"\$(docker compose -p omid -f '$COMPOSE' -f '$WORK/override.yml' exec -T omi omi key show 2>/dev/null)\" = '$PK_D' ] && [ -n '$PK_D' ]")" yes
check "publish mode: the restarted container creates no new key" "$(docker compose -p omid -f "$COMPOSE" logs omi 2>&1 | grep -c "created this node's author key" | tr -d ' ')" 0
dc omid down -v >/dev/null 2>&1

echo "== B: second stack peering with A over wss (tls internal)"
if grep -q 'OMI_TLS' "$COMPOSE"; then
  dc omia down >/dev/null 2>&1
  OMI_PEERS= OMI_NAME=omi-ci-a OMI_DOMAIN=node-a.test OMI_TLS=internal OMI_HTTP_PORT=$HA OMI_HTTPS_PORT=$SA OMI_INGEST=review dc omia up -d >/dev/null 2>&1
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
  check "A's signing key still unchanged" "$(keysum omia)" "$KEY_BEFORE"
else
  skip "peering between two compose stacks: the compose file has no TLS option for a test CA (OMI_TLS=internal), and plain ws:// peers on non-loopback hosts are refused by design"
fi

echo "== RESULT pass=$PASS fail=$FAIL skip=$SKIP"
if [ "$FAIL" -ne 0 ]; then
  printf '  failed: %s\n' "${FAILED[@]}"
  for p in omia omib omid; do dc "$p" logs --tail 40 2>/dev/null; done
  exit 1
fi
