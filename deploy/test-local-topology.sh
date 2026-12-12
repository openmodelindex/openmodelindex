#!/bin/sh
# Reproducible multi-node deployment test on one machine (macOS or Linux, no root).
#
# Simulates independent hosts: each host has its own install root (releases/current
# layout from deploy/lib.sh), node home and Caddy instance with its own internal CA and
# hostname (nodeN.localhost). Peers connect only through wss:// via Caddy, as on the
# internet. Then it interrupts and blocks a node mid-sync, takes one node down, adds a
# fourth, restores a backup into a fifth, and upgrades and rolls back a node.
#
#   STRFRY_BINARY=... NAK_BINARY=... sh deploy/test-local-topology.sh
#
# Environment:
#   STRFRY_BINARY, NAK_BINARY  pinned strfry and nak (required; avoids building per host)
#   GEN_EVENTS                 synthetic 0.2 event generator (research/experiments/claude/
#                              gen-events); built with `go` when unset and go is available
#   EVENTS                     number of synthetic events (default 20000)
#   BASE_PORT                  first port (default 18200; uses BASE_PORT..BASE_PORT+130)
#   TEST_REF                   commit to deploy (default HEAD of this repository)
#   UPGRADE_REF                second commit for the upgrade/rollback test (default 5c3141a)
#   KEEP=1                     keep the temporary directory
#   TEST_DIR                   use this directory instead of a new temporary one
#
# Needs: caddy, python3, openssl, git; nginx optional (alternative proxy check).
set -u

REPO="$(cd "$(dirname "$0")/.." && pwd)"
: "${STRFRY_BINARY:?set STRFRY_BINARY to strfry built at the pinned commit}"
: "${NAK_BINARY:?set NAK_BINARY to the pinned nak}"
EVENTS="${EVENTS:-20000}"
BASE_PORT="${BASE_PORT:-18200}"
TEST_REF="${TEST_REF:-$(git -C "$REPO" rev-parse HEAD)}"
UPGRADE_REF="${UPGRADE_REF:-5c3141a}"
T="${TEST_DIR:-$(mktemp -d "${TMPDIR:-/tmp}/omi-topology.XXXXXX")}"
mkdir -p "$T"
T="$(cd "$T" && pwd -P)"
command -v caddy >/dev/null || { echo "caddy is required (brew install caddy / apt install caddy)"; exit 1; }

PASS=0; FAILS=0; FINDINGS=""
pass() { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$*"; }
failt() { FAILS=$((FAILS + 1)); printf 'FAIL  %s\n' "$*"; }
check() { name="$1"; shift; if "$@"; then pass "$name"; else failt "$name"; fi; }
finding() { FINDINGS="$FINDINGS
  - $*"; printf 'NOTE  %s\n' "$*"; }
step() { printf '\n== %s\n' "$*"; }
now() { python3 -c 'import time; print("%.1f" % time.time())'; }

relay_port() { echo $((BASE_PORT + 10 + $1)); }
web_port() { echo $((BASE_PORT + 20 + $1)); }
https_port() { echo $((BASE_PORT + 100 + $1)); }
http_port() { echo $((BASE_PORT + 115 + $1)); }
url() { echo "wss://node$1.localhost:$(https_port "$1")"; }
H() { echo "$T/host$1"; }                       # simulated host root
omi() { n="$1"; shift; "$(H "$n")/opt/current/bin/omi" --home "$(H "$n")/data/node" "$@"; }
cacert() { echo "$(H "$1")/caddy/pki/authorities/local/root.crt"; }
# Templates and helper scripts come from the deployed release; a commit from before deploy/
# existed falls back to this checkout (reported as a note).
ddir() { if [ -d "$(H "$1")/opt/current/deploy" ]; then echo "$(H "$1")/opt/current/deploy"; else echo "$REPO/deploy"; fi; }

cleanup() {
  for n in 1 2 3 4 5; do
    [ -x "$(H $n)/opt/current/bin/omi" ] && [ -f "$(H $n)/data/node/omi.conf" ] && omi "$n" stop >/dev/null 2>&1
    for p in "$(H $n)"/*.pid; do [ -f "$p" ] && kill -CONT "$(cat "$p")" 2>/dev/null; [ -f "$p" ] && kill "$(cat "$p")" 2>/dev/null; done
  done
  [ -f "$T/nginx/nginx.pid" ] && kill "$(cat "$T/nginx/nginx.pid")" 2>/dev/null
  if [ "${KEEP:-0}" = 1 ]; then echo "kept $T"; else rm -rf "$T"; fi
}
trap cleanup EXIT INT TERM

# --- one simulated host: install (deploy/lib.sh), init, start relay, web, Caddy -------------
setup_host() {  # setup_host N [peers...]
  n="$1"; shift
  mkdir -p "$(H "$n")"
  (
    OMI_ROOT="$(H "$n")/opt"; OMI_DATA="$(H "$n")/data"; OMI_REPO_URL="$REPO"; PROG="host$n"
    export OMI_ROOT OMI_DATA OMI_REPO_URL
    . "$REPO/deploy/lib.sh"
    mkdir -p "$OMI_ROOT/releases" "$OMI_ROOT/build" "$OMI_DATA/backups"
    update_mirror
    install_release "$TEST_REF" "$STRFRY_BINARY" "$NAK_BINARY" >/dev/null
    switch_current "$RELEASE_DIR" >/dev/null
  ) || return 1
  omi "$n" init --name "node$n" --port "$(relay_port "$n")" >/dev/null || return 1
  # Short timeouts so blocked peers are detected quickly in the test.
  python3 - "$(H "$n")/data/node/omi.conf" "$T/test-cas.pem" <<'PY'
import re, sys
p = sys.argv[1]; s = open(p).read()
s = re.sub(r"(?m)^timeout = .*$", "timeout = 60", s)
s = re.sub(r"(?m)^idle_timeout = .*$", "idle_timeout = 10", s)
# omi verifies peer certificates itself (strfry does not); trust the test hosts' Caddy CAs.
s = re.sub(r"(?m)^ca_file =.*$", "ca_file = " + sys.argv[2], s)
open(p, "w").write(s)
PY
  for p in "$@"; do omi "$n" peer add "$p" >/dev/null || return 1; done
  omi "$n" start >/dev/null || return 1
  start_web "$n"
  start_caddy "$n"
  refresh_cas "$n"
}

# Bundle of every simulated host's Caddy root CA, used as [sync] ca_file on every node.
refresh_cas() {
  i=0; while [ ! -s "$(cacert "$1")" ] && [ $i -lt 50 ]; do sleep 0.2; i=$((i + 1)); done
  : > "$T/test-cas.pem.new"
  for c in "$T"/host*/caddy/pki/authorities/local/root.crt; do [ -s "$c" ] && cat "$c" >> "$T/test-cas.pem.new"; done
  mv "$T/test-cas.pem.new" "$T/test-cas.pem"
}

start_web() {
  n="$1"
  cur="$(H "$n")/opt/current"
  if [ ! -x "$cur/bin/omi-web" ] && ! "$cur/bin/omi" serve --help >/dev/null 2>&1 && [ -x "$REPO/node/bin/omi-web" ]; then
    # Release has no search page installed yet: run the checkout's omi-web against this node.
    OMI_STRFRY="$cur/bin/strfry" "$REPO/node/bin/omi-web" --home "$(H "$n")/data/node" --bind 127.0.0.1 \
      --port "$(web_port "$n")" > "$(H "$n")/web.log" 2>&1 &
    echo $! > "$(H "$n")/web.pid"
    WEB_FROM_CHECKOUT=1
    return 0
  fi
  OMI_HOME="$(H "$n")/data/node" OMI_WEB_PORT="$(web_port "$n")" \
    OMI_PREFIX="$(H "$n")/opt/current" sh "$(ddir "$n")/omi-web-launch.sh" > "$(H "$n")/web.log" 2>&1 &
  echo $! > "$(H "$n")/web.pid"
}

start_caddy() {
  n="$1"; d="$(H "$n")"
  sed -e "s/@DOMAIN@/node$n.localhost/" -e "s/@RELAY_PORT@/$(relay_port "$n")/" -e "s/@WEB_PORT@/$(web_port "$n")/" \
    "$(ddir "$n")/Caddyfile" > "$d/site.caddy"
  cat > "$d/Caddyfile" <<EOF
{
	admin off
	local_certs
	skip_install_trust
	persist_config off
	http_port $(http_port "$n")
	https_port $(https_port "$n")
	storage file_system $d/caddy
}
import $d/site.caddy
EOF
  caddy run --adapter caddyfile --config "$d/Caddyfile" > "$d/caddy.log" 2>&1 &
  echo $! > "$d/caddy.pid"
  i=0
  while [ $i -lt 50 ]; do
    [ -f "$(cacert "$n")" ] && curl -s --cacert "$(cacert "$n")" -H 'Accept: application/nostr+json' "https://node$n.localhost:$(https_port "$n")/" >/dev/null 2>&1 && return 0
    i=$((i + 1)); sleep 0.2
  done
  echo "caddy for node$n did not come up; see $d/caddy.log"; return 1
}

stop_caddy() { kill "$(cat "$(H "$1")/caddy.pid")" 2>/dev/null; sleep 0.5; }

idset() {  # prints "<count> <digest of sorted ids>" for node N
  "$(H "$1")/opt/current/bin/strfry" --config="$(H "$1")/data/node/strfry.conf" scan '{}' 2>/dev/null |
    python3 -c 'import sys, json, hashlib
ids = sorted(json.loads(l)["id"] for l in sys.stdin if l.strip())
print(len(ids), hashlib.sha256("".join(ids).encode()).hexdigest()[:16])'
}
same_sets() {  # same_sets N M ...
  first="$(idset "$1")"; shift
  for m in "$@"; do [ "$(idset "$m")" = "$first" ] || return 1; done
  return 0
}
sync_until_complete() {  # node N: up to 4 rounds until every reachable peer is complete
  n="$1"; r=0
  while [ $r -lt 4 ]; do
    omi "$n" sync --force > "$T/sync-$n.out" 2>&1 && return 0
    r=$((r + 1))
  done
  cat "$T/sync-$n.out"; return 1
}
peer_status() { omi "$1" status --json | python3 -c 'import json, sys; print(json.load(sys.stdin)["peers"].get(sys.argv[1], {}).get("last_status"))' "$2"; }

echo "test directory: $T"
[ -d "$REPO/.git" ] && git -C "$REPO" cat-file -e "$TEST_REF:deploy/Caddyfile" 2>/dev/null || finding "commit $TEST_REF has no deploy/; templates taken from the working tree"
echo "deploying commit $TEST_REF (upgrade test: $UPGRADE_REF); ports $BASE_PORT..$((BASE_PORT + 130))"

# --- events ---------------------------------------------------------------------------------
step "synthetic events"
GEN="${GEN_EVENTS:-}"
if [ -z "$GEN" ] && command -v go >/dev/null; then
  (cd "$REPO/research/experiments/claude/gen-events" && go build -o "$T/gen-events" .) && GEN="$T/gen-events"
fi
if [ -n "$GEN" ]; then
  "$GEN" -n "$EVENTS" -profile v0.2 -seed 7 > "$T/all.jsonl" 2>/dev/null
  # node1 gets the first 95%, node2 the last 10% (overlap 5%), so both directions carry data.
  a=$((EVENTS * 95 / 100)); b=$((EVENTS * 90 / 100))
  head -n "$a" "$T/all.jsonl" > "$T/n1.jsonl"
  tail -n +"$((b + 1))" "$T/all.jsonl" > "$T/n2.jsonl"
else
  echo "no event generator; using node/fixtures (small)"
  grep -v '^#' "$REPO/node/fixtures/events.jsonl" > "$T/n1.jsonl"; : > "$T/n2.jsonl"; EVENTS=0
fi
echo "events: $(wc -l < "$T/n1.jsonl") for node1, $(wc -l < "$T/n2.jsonl") for node2"

# --- three independent hosts, full mesh over wss:// through Caddy ---------------------------
step "three hosts (full mesh, wss through Caddy, internal CA per host)"
check "host1 set up" setup_host 1 "$(url 2)" "$(url 3)"
check "host2 set up" setup_host 2 "$(url 1)" "$(url 3)"
check "host3 set up" setup_host 3 "$(url 1)" "$(url 2)"
for n in 1 2 3; do
  check "node$n: NIP-11 through Caddy (verified TLS, Accept header routing)" \
    sh -c "curl -fsS --cacert '$(cacert $n)' -H 'Accept: application/nostr+json' https://node$n.localhost:$(https_port $n)/ | grep -q '\"name\":\"node$n\"'"
done
[ "${WEB_FROM_CHECKOUT:-0}" = 1 ] && finding "release has no search page installed; omi-web from this checkout was run behind Caddy instead"
sleep 2
code="$(curl -s -o "$T/web1.html" -w '%{http_code}' --cacert "$(cacert 1)" "https://node1.localhost:$(https_port 1)/")"
if [ "$code" = 200 ]; then pass "node1: search page through Caddy (HTTP 200)"
  check "node1: search query through Caddy answers 200" sh -c "curl -s -o /dev/null -w '%{http_code}' --cacert '$(cacert 1)' 'https://node1.localhost:$(https_port 1)/?q=model' | grep -q 200"
elif [ "$code" = 503 ] && grep -q "not available" "$T/web1.html"; then
  pass "node1: no search page in this release; Caddy fallback answers 503 with relay address"
  finding "deployed commit has no search page (omi serve / omi-web not installed by install.sh); fallback page shown"
else failt "node1: GET / returned HTTP $code"; fi
check "node1: plain HTTP port redirects to HTTPS" \
  sh -c "curl -s -o /dev/null -w '%{http_code}' http://node1.localhost:$(http_port 1)/ | grep -q 308"

step "load data"
t0="$(now)"; omi 1 import "$T/n1.jsonl" > "$T/import1.out" 2>&1; rc=$?
echo "import into node1: $(python3 -c "print(round($(now) - $t0, 1))") s"; tail -n 2 "$T/import1.out"
check "node1 import exit 0" [ "$rc" = 0 ]
if [ -s "$T/n2.jsonl" ]; then omi 2 import "$T/n2.jsonl" > "$T/import2.out" 2>&1; check "node2 import exit 0" [ $? = 0 ]; fi
omi 3 key new >/dev/null && omi 3 publish "$REPO/node/examples/listing-torrent.json" > "$T/pub3.out" 2>&1
check "node3 publishes a listing with its own key" [ $? = 0 ]

# --- interruption mid-sync ----------------------------------------------------------------
step "interrupt node1's proxy while node2 pulls from it"
omi 2 sync --peer "$(url 1)" --force > "$T/int.out" 2>&1 &
sp=$!
sleep 2; stop_caddy 1
wait $sp; rc=$?
cat "$T/int.out"
check "interrupted sync reported as not complete (exit 2)" [ "$rc" = 2 ]
check "node2 still healthy after interruption" sh -c "'$(H 2)/opt/current/bin/omi' --home '$(H 2)/data/node' status --json | grep -q '\"running\": true'"
echo "node2 after interruption: $(idset 2)"
start_caddy 1 >/dev/null
t0="$(now)"
check "resumed sync node2<->node1 completes" sync_until_complete 2
echo "resume took $(python3 -c "print(round($(now) - $t0, 1))") s"; cat "$T/sync-2.out"

step "blocked peer (proxy process frozen with SIGSTOP: TCP accepts, nothing answers)"
kill -STOP "$(cat "$(H 1)/caddy.pid")"
t0="$(now)"
omi 3 sync --peer "$(url 1)" --force > "$T/block.out" 2>&1; rc=$?
el="$(python3 -c "print(round($(now) - $t0, 1))")"
cat "$T/block.out"
check "sync to a frozen peer fails instead of hanging (took $el s, limit timeout=60)" [ "$rc" = 2 ]
kill -CONT "$(cat "$(H 1)/caddy.pid")"

step "full mesh rounds"
for n in 1 2 3 1 2 3; do omi "$n" sync --force > "$T/mesh-$n.out" 2>&1; done
for n in 1 2 3; do sed "s/^/  node$n: /" "$T/mesh-$n.out"; done
check "nodes 1, 2, 3 hold identical event sets ($(idset 1))" same_sets 1 2 3

# --- one node down, a fourth joins ------------------------------------------------------------
step "node3 goes down; node1 publishes; node4 joins with peers node1 and node2"
omi 3 stop >/dev/null; stop_caddy 3
omi 1 key new >/dev/null && omi 1 publish "$REPO/node/examples/listing-ipfs.json" >/dev/null 2>&1
check "node1 publishes while node3 is down" [ $? = 0 ]
omi 1 sync --force > "$T/down1.out" 2>&1; cat "$T/down1.out"
check "node1: peer node3 reported failed, node2 complete" \
  sh -c "grep -q '$(url 3) *failed' '$T/down1.out' && grep -q '$(url 2) *complete' '$T/down1.out'"
check "health check flags the down peer and still passes the rest" \
  sh -c "sh '$REPO/deploy/healthcheck.sh' --no-systemd --home '$(H 1)/data/node' --backup-dir '$(H 1)/data/backups' --omi '$(H 1)/opt/current/bin/omi' --url https://node1.localhost:$(https_port 1) --cacert '$(cacert 1)' > '$T/hc-down.out'; grep -q '^WARN peer $(url 3)' '$T/hc-down.out' && grep -q '^OK   public-nip11' '$T/hc-down.out'"
cat "$T/hc-down.out"
t0="$(now)"
check "host4 set up" setup_host 4 "$(url 1)" "$(url 2)"
check "node4 bootstraps from node1 and node2" sync_until_complete 4
echo "node4 bootstrap: $(python3 -c "print(round($(now) - $t0, 1))") s"; cat "$T/sync-4.out"
check "node4 holds the same set as node1 and node2 ($(idset 4))" same_sets 1 2 4

step "node3 comes back"
omi 3 start >/dev/null; start_caddy 3 >/dev/null
check "node3 catches up" sync_until_complete 3
check "nodes 1-4 identical" same_sets 1 2 3 4

# --- backup and restore ---------------------------------------------------------------------
step "backup (deploy/backup.sh) and restore into a fresh node5"
OMI_PREFIX="$(H 1)/opt/current" sh "$REPO/deploy/backup.sh" --home "$(H 1)/data/node" --out "$(H 1)/data/backups" > "$T/backup.out" 2>&1
check "backup.sh exit 0" [ $? = 0 ]
cat "$T/backup.out"
snap="$(ls "$(H 1)"/data/backups/*.jsonl.gz | tail -n 1)"; man="${snap%.jsonl.gz}.manifest.json"
ls -l "$snap" "$man" | awk '{print "  " $5 " bytes  " $NF}'
echo "  db size node1: $(du -sk "$(H 1)/data/node/db" | cut -f1) KiB for $(idset 1 | cut -d' ' -f1) events"
mkdir -p "$(H 5)"
( OMI_ROOT="$(H 5)/opt"; OMI_DATA="$(H 5)/data"; OMI_REPO_URL="$REPO"; PROG=host5; export OMI_ROOT OMI_DATA OMI_REPO_URL
  . "$REPO/deploy/lib.sh"; mkdir -p "$OMI_ROOT/releases" "$OMI_ROOT/build"; update_mirror
  install_release "$TEST_REF" "$STRFRY_BINARY" "$NAK_BINARY" >/dev/null; switch_current "$RELEASE_DIR" >/dev/null )
omi 5 init --name node5 --port "$(relay_port 5)" >/dev/null && omi 5 start >/dev/null
t0="$(now)"
omi 5 import "$snap" --manifest "$man" > "$T/restore.out" 2>&1
check "restore with manifest exit 0 ($(python3 -c "print(round($(now) - $t0, 1))") s)" [ $? = 0 ]
check "restored node5 equals node1" same_sets 1 5
check "health check all OK on node1 after backup" \
  sh -c "sh '$REPO/deploy/healthcheck.sh' --no-systemd --home '$(H 1)/data/node' --backup-dir '$(H 1)/data/backups' --omi '$(H 1)/opt/current/bin/omi' --url https://node1.localhost:$(https_port 1) --cacert '$(cacert 1)' > '$T/hc.out'; r=\$?; [ \$r -le 1 ] && grep -q '^OK   backups' '$T/hc.out' && grep -q '^OK   public-ws' '$T/hc.out'"
cat "$T/hc.out"

# --- upgrade and rollback -----------------------------------------------------------------
step "upgrade.sh to $UPGRADE_REF and --rollback on host1 (no systemd)"
before="$(idset 1)"
OMI_ROOT="$(H 1)/opt" OMI_DATA="$(H 1)/data" sh "$REPO/deploy/upgrade.sh" --no-systemd --repo "$REPO" --ref "$UPGRADE_REF" \
  --strfry-binary "$STRFRY_BINARY" --nak-binary "$NAK_BINARY" > "$T/up.out" 2>&1
check "upgrade.sh exit 0" [ $? = 0 ]
sed 's/^/  /' "$T/up.out"
check "current points at $UPGRADE_REF" sh -c "grep -q 'commit=$(git -C "$REPO" rev-parse "$UPGRADE_REF")' '$(H 1)/opt/current/RELEASE'"
check "relay up with the same events after upgrade" [ "$(idset 1)" = "$before" ]
check "node2 syncs with upgraded node1" sh -c "'$(H 2)/opt/current/bin/omi' --home '$(H 2)/data/node' sync --peer '$(url 1)' --force >/dev/null"
OMI_ROOT="$(H 1)/opt" OMI_DATA="$(H 1)/data" sh "$REPO/deploy/upgrade.sh" --no-systemd --rollback > "$T/rb.out" 2>&1
check "upgrade.sh --rollback exit 0" [ $? = 0 ]
sed 's/^/  /' "$T/rb.out"
check "current points back at $TEST_REF" sh -c "grep -q 'commit=$TEST_REF' '$(H 1)/opt/current/RELEASE'"
check "relay up with the same events after rollback" [ "$(idset 1)" = "$before" ]
OMI_ROOT="$(H 1)/opt" sh "$REPO/deploy/upgrade.sh" --list | sed 's/^/  /'
check "upgrading again to the installed release is a no-op" \
  sh -c "OMI_ROOT='$(H 1)/opt' OMI_DATA='$(H 1)/data' sh '$REPO/deploy/upgrade.sh' --no-systemd --repo '$REPO' --ref '$TEST_REF' | grep -q 'already current'"

# --- TLS certificate verification by strfry's sync client ---------------------------------------
step "does strfry's sync client verify TLS certificates?"
openssl req -x509 -newkey rsa:2048 -nodes -keyout "$T/wrong.key" -out "$T/wrong.crt" -days 2 -subj /CN=wrong.invalid >/dev/null 2>&1
if command -v nginx >/dev/null; then
  mkdir -p "$T/nginx/logs"
  NG_HTTPS=$((BASE_PORT + 125)); NG_HTTP=$((BASE_PORT + 126))
  sed -e "s/@DOMAIN@/node1.localhost/" -e "s/@RELAY_PORT@/$(relay_port 1)/" -e "s/@WEB_PORT@/$(web_port 1)/" \
      -e "s/@HTTP_PORT@/$NG_HTTP/" -e "s/@HTTPS_PORT@/$NG_HTTPS/" -e "s#@CERT_FILE@#$T/wrong.crt#" -e "s#@KEY_FILE@#$T/wrong.key#" \
      "$REPO/deploy/nginx/omi.conf" > "$T/nginx/site.conf"
  cat > "$T/nginx/nginx.conf" <<EOF
worker_processes 1;
pid $T/nginx/nginx.pid;
error_log $T/nginx/logs/error.log;
events { worker_connections 256; }
http {
  client_body_temp_path $T/nginx/b; proxy_temp_path $T/nginx/p; fastcgi_temp_path $T/nginx/f;
  uwsgi_temp_path $T/nginx/u; scgi_temp_path $T/nginx/s;
  include $T/nginx/site.conf;
}
EOF
  check "nginx alternative config passes nginx -t" nginx -p "$T/nginx" -c "$T/nginx/nginx.conf" -t -q
  nginx -p "$T/nginx" -c "$T/nginx/nginx.conf"; sleep 1
  check "nginx: NIP-11 routed to strfry" sh -c "curl -sk -H 'Accept: application/nostr+json' https://node1.localhost:$NG_HTTPS/ | grep -q '\"name\":\"node1\"'"
  code="$(curl -sk -o /dev/null -w '%{http_code}' "https://node1.localhost:$NG_HTTPS/")"
  check "nginx: GET / routed to the search page or its fallback (HTTP $code)" sh -c "[ '$code' = 200 ] || [ '$code' = 503 ]"
  # strfry's own TLS client accepts any certificate; omi's pre-sync check must refuse this one.
  if omi 2 sync --peer "wss://node1.localhost:$NG_HTTPS" --force > "$T/wrongcert.out" 2>&1; then
    cat "$T/wrongcert.out"
    failt "omi sync accepted a self-signed certificate for the wrong hostname (CN=wrong.invalid)"
  else
    check "omi sync refuses a wrong-hostname self-signed certificate" grep -q "TLS certificate check failed" "$T/wrongcert.out"
  fi
  check "healthcheck.sh (Python TLS) rejects the wrong certificate" \
    sh -c "sh '$REPO/deploy/healthcheck.sh' --no-systemd --home '$(H 1)/data/node' --backup-dir '$(H 1)/data/backups' --omi '$(H 1)/opt/current/bin/omi' --url https://node1.localhost:$NG_HTTPS | grep -q '^FAIL public-nip11.*CERTIFICATE_VERIFY_FAILED'"
  kill "$(cat "$T/nginx/nginx.pid")" 2>/dev/null
else
  echo "nginx not installed; skipping the nginx checks"
fi
# Without the test CAs in ca_file, the same peer must be refused.
cp "$(H 2)/data/node/omi.conf" "$T/omi2.conf.bak"
sed -e 's|^ca_file =.*$|ca_file =|' "$T/omi2.conf.bak" > "$(H 2)/data/node/omi.conf"
if omi 2 sync --peer "$(url 3)" --force > "$T/untrusted.out" 2>&1; then
  failt "omi sync to node3 succeeded although node3's CA is not trusted"
else
  check "omi sync refuses a peer whose CA is not trusted" grep -q "TLS certificate check failed" "$T/untrusted.out"
fi
cp "$T/omi2.conf.bak" "$(H 2)/data/node/omi.conf"

step "summary"
echo "passed: $PASS  failed: $FAILS"
[ -n "$FINDINGS" ] && printf 'findings:%s\n' "$FINDINGS"
[ "$FAILS" = 0 ]
