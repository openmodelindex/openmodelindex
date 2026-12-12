#!/usr/bin/env bash
# Publish the initial catalog into one local test node, add the importer's labels,
# sync with a second node and check that both hold the same event set.
# Also checks that a second import run creates no duplicates. Loopback only.
#
#   STRFRY_BINARY=/path/strfry NAK_BINARY=/path/nak BASE_PORT=18400 bash node/importers/two_node_test.sh
#
# Exit status 0 only if every check passes.
set -uo pipefail
exec </dev/null   # nak reads stdin when it is not a terminal

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
OMI_BIN="$REPO/node/bin/omi"
BASE_PORT="${BASE_PORT:-18400}"
export OMI_STRFRY="${STRFRY_BINARY:-$(command -v strfry)}" OMI_NAK="${NAK_BINARY:-$(command -v nak)}"
ROOT="$(mktemp -d "${TMPDIR:-/tmp}/omi-import-test.XXXXXX")"
PASS=0; FAIL=0
IMP=(python3 -I "$HERE/omi_import_archive.py")

omi() { local h="$1"; shift; "$OMI_BIN" --home "$ROOT/$h" "$@"; }
check() { if [ "$2" = "$3" ]; then echo "PASS $1"; PASS=$((PASS+1)); else echo "FAIL $1 (got '$2', want '$3')"; FAIL=$((FAIL+1)); fi; }
ids() { "$OMI_STRFRY" --config="$ROOT/$1/strfry.conf" scan '{}' 2>/dev/null | python3 -I -c 'import sys,json; print("\n".join(sorted(json.loads(l)["id"] for l in sys.stdin if l.startswith("{"))))'; }
cleanup() { omi A stop >/dev/null 2>&1; omi B stop >/dev/null 2>&1; [ "${KEEP:-0}" = 1 ] && echo "kept $ROOT" || rm -rf "$ROOT"; }
trap cleanup EXIT

omi A init --name import-a --port "$BASE_PORT" >/dev/null
omi B init --name import-b --port "$((BASE_PORT+1))" >/dev/null
omi A key new >/dev/null
AUTHOR="$(omi A key show | grep -oE '[0-9a-f]{64}' | head -1)"
omi A start >/dev/null; omi B start >/dev/null; sleep 1

N=$(grep -c . "$REPO/catalog/initial/listings.jsonl")
omi A publish "$REPO/catalog/initial/listings.jsonl" > "$ROOT/pub1.log" 2>&1
check "all $N initial listings published" "$(grep -c '^published' "$ROOT/pub1.log")" "$N"

omi A search --json --limit 100000 > "$ROOT/a-events.json"
"${IMP[@]}" labels --claims "$REPO/catalog/initial/claims.jsonl" --events "$ROOT/a-events.json" \
  --author "$AUTHOR" --out "$ROOT/labels.jsonl" > "$ROOT/labels.log"
L=$(grep -c . "$ROOT/labels.jsonl")
"${IMP[@]}" validate "$ROOT/labels.jsonl" > /dev/null; check "label templates validate" "$?" 0
omi A publish "$ROOT/labels.jsonl" > "$ROOT/pub2.log" 2>&1
check "all $L labels published" "$(grep -c '^published' "$ROOT/pub2.log")" "$L"
check "node A holds listings + labels" "$(ids A | grep -c .)" "$((N+L))"

# Second import run against the node: nothing new, nothing to correct.
"$OMI_STRFRY" --config="$ROOT/A/strfry.conf" scan '{}' 2>/dev/null > "$ROOT/a-all.jsonl"
"${IMP[@]}" convert --source openface --source 6529 --cache "${OMI_IMPORT_CACHE:-$HOME/.cache/omi-import}" --offline \
  --selection "$REPO/catalog/selection.json" --hf-small-files --commit 83078487ae701445d746e5cdd9f479d600efa459 \
  --existing "$ROOT/a-all.jsonl" --author "$AUTHOR" --state "$ROOT/state.json" --out "$ROOT/rerun" > "$ROOT/rerun.log" 2>&1
check "rerun emits no new initial listings" "$(grep -c . "$ROOT/rerun/initial.jsonl")" 0
check "rerun finds every initial listing unchanged in the node" \
  "$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["counts"]["unchanged_in_node"])' "$ROOT/rerun/summary.json")" "$N"
"${IMP[@]}" labels --claims "$REPO/catalog/initial/claims.jsonl" --events "$ROOT/a-all.jsonl" --existing "$ROOT/a-all.jsonl" \
  --author "$AUTHOR" --out "$ROOT/labels2.jsonl" > /dev/null
check "rerun of labels emits none" "$(grep -c . "$ROOT/labels2.jsonl")" 0
# Republishing the same templates gives the same event ids (deterministic created_at).
omi A publish "$REPO/catalog/initial/listings.jsonl" > /dev/null 2>&1
check "republish adds no events" "$(ids A | grep -c .)" "$((N+L))"

# Replication to B.
omi B peer add "ws://127.0.0.1:$BASE_PORT" >/dev/null
omi B sync --force > "$ROOT/sync.log" 2>&1; check "sync exit status" "$?" 0
check "B holds the same event set as A" "$(ids B | shasum -a 256 | cut -c1-16)" "$(ids A | shasum -a 256 | cut -c1-16)"
check "B event count" "$(ids B | grep -c .)" "$((N+L))"

echo "pass=$PASS fail=$FAIL"
[ "$FAIL" = 0 ]
