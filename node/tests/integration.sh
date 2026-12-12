#!/usr/bin/env bash
# End-to-end integration check (the sprint's final verification list), on loopback.
#
#   STRFRY_BINARY=/path/strfry NAK_BINARY=/path/nak BASE_PORT=19300 bash node/tests/integration.sh
#
#  1 clean checkout of HEAD (git clone of this repository into a temp dir; nothing is pushed)
#  2 install it with install.sh into a temp prefix; run the unit tests from the checkout
#  3 three nodes A, B, C (chain A <- B <- C, no node privileged)
#  4 publish the permitted initial catalog (catalog/initial) and its labels on A
#  5 replication: complete ID sets equal on A, B, C
#  6 search through the web interface (omi serve) on C
#  7 disconnect B, publish on A, reconnect B: the new listing reaches C
#  8 destroy A entirely
#  9 bootstrap new node D from C only
# 10 restore node E from C's exported snapshot (offline), then reconcile with D
# 11 the web interface on E serves the catalog with A gone
# 12 no mandatory central infrastructure: no configured peer, default or code path
#    points at a fixed host; every peer is a local test node
#
# The full conformance suite (node/tests/conformance.sh) is separate. Exit 0 only if all pass.
set -uo pipefail
exec </dev/null

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
BASE_PORT="${BASE_PORT:-19300}"
: "${STRFRY_BINARY:?set STRFRY_BINARY}" "${NAK_BINARY:?set NAK_BINARY}"
ROOT="$(mktemp -d "${TMPDIR:-/tmp}/omi-integration.XXXXXX")"; touch "$ROOT/.omi-integration-root"
PREFIX="$ROOT/prefix"; PASS=0; FAIL=0; FAILED=(); WEB_PIDS=()

cleanup() {
  for p in "${WEB_PIDS[@]:-}"; do [ -n "$p" ] && kill "$p" 2>/dev/null; done
  for h in "$ROOT"/homes/*; do [ -f "$h/omi.conf" ] && "$PREFIX/bin/omi" --home "$h" stop >/dev/null 2>&1; done
  [ "${KEEP:-0}" = 1 ] && { echo "kept $ROOT"; return; }
  case "$ROOT" in "${TMPDIR:-/tmp}"/omi-integration.*|"${TMPDIR%/}"/omi-integration.*)
    [ -f "$ROOT/.omi-integration-root" ] && rm -rf "$ROOT" ;; esac
}
trap cleanup EXIT

check() { if [ "$2" = "$3" ]; then PASS=$((PASS+1)); echo "  PASS $1"; else FAIL=$((FAIL+1)); FAILED+=("$1"); echo "  FAIL $1 (got '$2', want '$3')"; fi; }
section() { echo "== $*"; }
port() { case "$1" in A) echo $((BASE_PORT+1));; B) echo $((BASE_PORT+2));; C) echo $((BASE_PORT+3));; D) echo $((BASE_PORT+4));; E) echo $((BASE_PORT+5));; esac; }
webport() { case "$1" in C) echo $((BASE_PORT+13));; E) echo $((BASE_PORT+15));; esac; }
url() { echo "ws://127.0.0.1:$(port "$1")"; }
omi() { local n="$1"; shift; "$PREFIX/bin/omi" --home "$ROOT/homes/$n" "$@"; }
sha() { if command -v sha256sum >/dev/null; then sha256sum | cut -c1-16; else shasum -a 256 | cut -c1-16; fi; }
ids() { "$PREFIX/bin/strfry" --config="$ROOT/homes/$1/strfry.conf" export 2>/dev/null | python3 -I -c 'import sys,json
print("\n".join(sorted(json.loads(l)["id"] for l in sys.stdin if l.strip())))'; }
count() { ids "$1" | grep -c .; }
same() { [ "$(ids "$1" | sha)" = "$(ids "$2" | sha)" ] && echo yes || echo no; }
has() { ids "$1" | grep -qx "$2" && echo yes || echo no; }
newnode() { omi "$1" init --name "int-$1" --port "$(port "$1")" >/dev/null && omi "$1" start >/dev/null; }
web() {  # exec so that $! is the server itself and cleanup really stops it
  ( exec "$PREFIX/bin/omi" --home "$ROOT/homes/$1" serve --port "$(webport "$1")" ) > "$ROOT/web-$1.log" 2>&1 &
  local pid=$!; WEB_PIDS+=($pid)
  local i=0; until curl -fs "http://127.0.0.1:$(webport "$1")/" >/dev/null 2>&1 || [ $i -ge 50 ]; do sleep 0.2; i=$((i+1)); done
  check "web server on $1 started and is ours" "$(kill -0 $pid 2>/dev/null && echo yes || { cat "$ROOT/web-$1.log"; echo no; })" yes; }
get() { curl -fs --max-time 10 "http://127.0.0.1:$(webport "$1")$2"; }
# The search projection is built in the background after start; wait for a query to answer.
found() { local i=0; while [ $i -lt 60 ]; do
    if get "$1" "/api/search?q=$2" | python3 -I -c 'import json,sys;d=json.load(sys.stdin);r=d.get("results",d) if isinstance(d,dict) else d;sys.exit(0 if r else 1)' 2>/dev/null; then echo yes; return; fi
    sleep 0.5; i=$((i+1)); done; echo no; }

section "1-2 clean checkout, install, unit tests"
git clone -q "$REPO" "$ROOT/checkout"; check "clean clone of HEAD" "$(git -C "$ROOT/checkout" rev-parse HEAD)" "$(git -C "$REPO" rev-parse HEAD)"
sh "$ROOT/checkout/node/install.sh" --prefix "$PREFIX" --strfry-binary "$STRFRY_BINARY" --nak-binary "$NAK_BINARY" > "$ROOT/install.log" 2>&1
check "install.sh from the clean checkout" "$?" 0
export PATH="$PREFIX/bin:/usr/bin:/bin" OMI_NAK="$PREFIX/bin/nak" OMI_STRFRY="$PREFIX/bin/strfry"
( cd "$ROOT/checkout/node" && python3 -m unittest discover -s tests -p 'test_*.py' ) > "$ROOT/unit.log" 2>&1
check "unit tests from the clean checkout" "$?" 0
mkdir -p "$ROOT/homes"

section "3-5 three nodes, permitted catalog, replication"
for n in A B C; do newnode $n; done
check "installed omi has serve (omi-web installed)" "$(omi A serve --help-web >/dev/null 2>&1; echo $?)" 0
omi A key new >/dev/null; AUTHOR="$(omi A key show | grep -oE '[0-9a-f]{64}' | head -1)"
omi B peer add "$(url A)" >/dev/null; omi C peer add "$(url B)" >/dev/null
CAT="$ROOT/checkout/catalog/initial"
N=$(grep -c . "$CAT/listings.jsonl")
omi A publish "$CAT/listings.jsonl" > "$ROOT/pub.log" 2>&1
check "all $N catalog listings published on A" "$(grep -c '^published' "$ROOT/pub.log")" "$N"
omi A search --json --limit 100000 > "$ROOT/a-events.json"
python3 -I "$ROOT/checkout/node/importers/omi_import_archive.py" labels --claims "$CAT/claims.jsonl" \
  --events "$ROOT/a-events.json" --author "$AUTHOR" --out "$ROOT/labels.jsonl" > "$ROOT/labels.log" 2>&1
L=$(grep -c . "$ROOT/labels.jsonl")
omi A publish "$ROOT/labels.jsonl" > "$ROOT/pub2.log" 2>&1
check "all $L catalog labels published on A" "$(grep -c '^published' "$ROOT/pub2.log")" "$L"
omi B sync > "$ROOT/s1.log" 2>&1; omi C sync >> "$ROOT/s1.log" 2>&1
check "sync rounds report complete" "$(grep -c ' complete ' "$ROOT/s1.log")" 2
check "A = B" "$(same A B)" yes
check "B = C" "$(same B C)" yes
check "C holds every listing and label" "$(count C)" "$((N+L))"

section "6 search through the web interface on C"
web C
TITLE="$(python3 -I -c 'import json,sys
for l in open(sys.argv[1]):
    t=dict((x[0],x[1]) for x in json.loads(l)["tags"] if len(x)>1)
    print(t["title"].split()[0]); break' "$CAT/listings.jsonl")"
Q="$(python3 -I -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1]))' "$TITLE")"
check "web search on C finds '$TITLE' (index ready within 30 s)" "$(found C "$Q")" yes
LID="$(get C "/api/search?q=$Q" | python3 -I -c 'import json,sys;d=json.load(sys.stdin);r=d.get("results",d) if isinstance(d,dict) else d;print(r[0]["id"])' 2>/dev/null)"
PAGE="$(get C "/listing/$LID")"
check "listing page shows a magnet or IPFS locator" "$(printf '%s' "$PAGE" | grep -cE 'magnet:\?xt=|ipfs://' | awk '{print ($1>0)?"yes":"no"}')" yes
check "listing page shows labels as claims" "$(printf '%s' "$PAGE" | grep -ci 'claim' | awk '{print ($1>0)?"yes":"no"}')" yes
check "snapshot page responds" "$(get C /snapshot >/dev/null && echo yes || echo no)" yes

section "7 disconnect and reconnect"
omi B stop >/dev/null
NEWT='{"kind":7864,"content":"Synthetic integration listing. Not a real model.","tags":[["t","omi-v0.2"],["title","integration-reconnect-listing"],["publisher","Test Lab"],["r","https://example.invalid/int"],["revision","1"],["license","MIT"],["license_url","https://example.invalid/LICENSE"],["format","gguf"],["size","1"],["download","https://example.invalid/x.gguf"]]}'
NEW="$(printf '%s\n' "$NEWT" > "$ROOT/new.json"; omi A publish "$ROOT/new.json" 2>&1 | sed -n 's/^published \([0-9a-f]*\).*/\1/p')"
omi C sync --force > "$ROOT/s2.log" 2>&1; check "C's sync fails while B is down (exit 2)" "$?" 2
omi B start >/dev/null
omi B sync --force >/dev/null 2>&1; omi C sync --force >/dev/null 2>&1
check "after reconnect the new listing reached C" "$(has C "$NEW")" yes

section "8-9 destroy A; bootstrap D from C only"
omi A stop >/dev/null; rm -rf "$ROOT/homes/A"
check "A is gone" "$([ -e "$ROOT/homes/A" ] && echo no || echo yes)" yes
newnode D; omi D peer add "$(url C)" >/dev/null
omi D sync > "$ROOT/s3.log" 2>&1; check "D bootstrap sync exit 0" "$?" 0
check "D = C" "$(same C D)" yes

section "10 restore E from C's snapshot, then reconcile"
omi C export --gzip --out "$ROOT/snap" > "$ROOT/export.log" 2>&1; check "C export" "$?" 0
newnode E
omi E import "$ROOT"/snap/*.jsonl.gz --manifest "$ROOT"/snap/*.manifest.json > "$ROOT/import.log" 2>&1
check "verified offline import into E" "$?" 0
check "E = C right after restore" "$(same C E)" yes
omi D key new >/dev/null; DNEW="$(printf '%s\n' "${NEWT/integration-reconnect-listing/integration-after-snapshot}" > "$ROOT/d.json"; omi D publish "$ROOT/d.json" 2>&1 | sed -n 's/^published \([0-9a-f]*\).*/\1/p')"
omi E peer add "$(url D)" >/dev/null; omi E sync > "$ROOT/s4.log" 2>&1
check "E reconciles a post-snapshot listing from D" "$(has E "$DNEW")" yes

section "11 web interface on E without the original node"
web E
check "web search on E finds '$TITLE' (index ready within 30 s)" "$(found E "$Q")" yes
check "listing page on E" "$(get E "/listing/$LID" >/dev/null && echo yes || echo no)" yes

section "12 no mandatory central infrastructure"
check "every configured peer is a local test node" "$(cat "$ROOT"/homes/*/peers.txt | grep -v '^#' | grep -c . | tr -d ' ')/$(cat "$ROOT"/homes/*/peers.txt | grep -v '^#' | grep -c '^ws://127\.0\.0\.1:' | tr -d ' ')" \
  "$(cat "$ROOT"/homes/*/peers.txt | grep -v '^#' | grep -c . | tr -d ' ')/$(cat "$ROOT"/homes/*/peers.txt | grep -v '^#' | grep -c . | tr -d ' ')"
HOSTS="$(grep -rhoE '(wss?|https?)://[A-Za-z0-9.-]+' "$PREFIX/lib" "$PREFIX/bin/omi" "$PREFIX/bin/omi-web" 2>/dev/null \
  | grep -vE '://(127\.0\.0\.1|localhost|example\.(invalid|org|com)|\[::1\])' | sort -u)"
# Installed code may mention hosts only in comments or documentation links, never as defaults it contacts.
CONTACT="$(grep -rnE '(urlopen|create_connection|Request)\(' "$PREFIX/lib" | grep -vE '127\.0\.0\.1|local_url|u\.hostname|self\.|host, port|\(host, node\.port\)|# ' | wc -l | tr -d ' ')"
echo "  hosts mentioned in installed code: ${HOSTS:-none}" | tr '\n' ' '; echo
check "installed code opens network connections only to the local relay or configured peers" "$CONTACT" 0
omi F init --port "$((BASE_PORT+6))" >/dev/null
check "a new node starts with no peers configured" "$(grep -v '^#' "$ROOT/homes/F/peers.txt" | grep -c . | tr -d ' ')" 0

echo "== RESULT pass=$PASS fail=$FAIL"
[ "$FAIL" -eq 0 ] || { printf '  failed: %s\n' "${FAILED[@]}"; exit 1; }
