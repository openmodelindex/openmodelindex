#!/usr/bin/env bash
# Scale measurement on an installed OMI node package.
#
#   bash node/tests/scale.sh PREFIX EVENTS_JSONL [BASE_PORT]
#
# EVENTS_JSONL: valid OMI 0.2 events, e.g. from
#   research/experiments/claude/gen-events: go run . -n 10000 -profile v0.2 > events.jsonl
# Measures: verified import through admission, empty-node bootstrap sync,
# 1% two-sided divergence sync, no-change sync, and snapshot export plus verified import.
# Prints timings, then exits 0 only if every step exited 0 and every node ended with the
# complete expected ID set. Timings are informational; they are never pass/fail criteria.
set -uo pipefail
exec </dev/null
PREFIX="$1"; EVENTS="$2"; BASE_PORT="${3:-17800}"
ROOT="$(mktemp -d "${TMPDIR:-/tmp}/omi-scale.XXXXXX")"; touch "$ROOT/.omi-scale-root"
FAILS=0
omi() { local n="$1"; shift; "$PREFIX/bin/omi" --home "$ROOT/$n" "$@"; }
cleanup() { for n in A B C; do [ -f "$ROOT/$n/omi.conf" ] && omi $n stop >/dev/null 2>&1; done
  [ "${KEEP:-0}" = 1 ] && { echo "kept $ROOT"; return; }
  case "$ROOT" in "${TMPDIR:-/tmp}"/omi-scale.*|"${TMPDIR%/}"/omi-scale.*) [ -f "$ROOT/.omi-scale-root" ] && rm -rf "$ROOT" ;; esac; }
trap cleanup EXIT
sha() { if command -v sha256sum >/dev/null; then sha256sum | cut -c1-16; else shasum -a 256 | cut -c1-16; fi; }
ids() { "$PREFIX/bin/strfry" --config="$ROOT/$1/strfry.conf" export 2>/dev/null | python3 -c 'import sys,json
print("\n".join(sorted(json.loads(l)["id"] for l in sys.stdin if l.strip())))'; }
now() { python3 -c 'import time;print(time.time())'; }
# step LABEL CMD...: run CMD with output in last.log, print elapsed time and exit code, count failures.
step() { local label="$1"; shift; local s; s=$(now); "$@" > "$ROOT/last.log" 2>&1; local rc=$?
  [ "$rc" -eq 0 ] || FAILS=$((FAILS+1))
  printf '%-48s %s\n' "$label:" "$(python3 -c "import time;print('%.1f s (exit %d)' % (time.time()-$s, $rc))")"; }
expect() { # label actual wanted
  if [ "$2" = "$3" ]; then echo "  ok   $1"; else echo "  FAIL $1 (got $2, want $3)"; FAILS=$((FAILS+1)); fi; }

N=$(wc -l < "$EVENTS" | tr -d ' ')
D=$(( N / 100 )); [ "$D" -lt 1 ] && D=1
head -n $(( N - 2*D )) "$EVENTS" > "$ROOT/base.jsonl"
tail -n $(( 2*D )) "$EVENTS" | head -n $D > "$ROOT/onlyA.jsonl"
tail -n $D "$EVENTS" > "$ROOT/onlyB.jsonl"
WANT=$(python3 -c 'import sys,json
print("\n".join(sorted({json.loads(l)["id"] for l in open(sys.argv[1]) if l.strip()})))' "$EVENTS" | sha)
omi A init --port $((BASE_PORT+1)) >/dev/null && omi A start >/dev/null || { echo "node A did not start"; exit 1; }
omi B init --port $((BASE_PORT+2)) >/dev/null && omi B start >/dev/null || { echo "node B did not start"; exit 1; }
echo "events: $N (divergence $D per side)"
step "import $(( N - 2*D )) into A through admission" omi A import "$ROOT/base.jsonl"
echo "  $(tail -2 "$ROOT/last.log" | head -1)"
step "bootstrap empty B from A (omi sync)" omi B sync --peer ws://127.0.0.1:$((BASE_PORT+1))
echo "  $(cat "$ROOT/last.log")"
omi A import "$ROOT/onlyA.jsonl" >/dev/null || FAILS=$((FAILS+1))
omi B import "$ROOT/onlyB.jsonl" >/dev/null || FAILS=$((FAILS+1))
step "divergence sync ($D each side)" omi B sync --peer ws://127.0.0.1:$((BASE_PORT+1))
echo "  $(cat "$ROOT/last.log")"
step "no-change sync" omi B sync --peer ws://127.0.0.1:$((BASE_PORT+1))
expect "A holds every generated event" "$(ids A | sha)" "$WANT"
expect "B holds every generated event" "$(ids B | sha)" "$WANT"
echo "db size A: $(du -sh "$ROOT/A/db" | cut -f1)"
step "export A as a gzip snapshot" omi A export --gzip --out "$ROOT/snap"
omi C init --port $((BASE_PORT+3)) >/dev/null && omi C start >/dev/null || FAILS=$((FAILS+1))
step "verified snapshot import into empty C" bash -c 'exec "$1" --home "$2" import "$3"/snap/*.jsonl.gz --manifest "$3"/snap/*.manifest.json' _ "$PREFIX/bin/omi" "$ROOT/C" "$ROOT"
expect "C holds every generated event" "$(ids C | sha)" "$WANT"
echo "== SCALE RESULT events=$N failures=$FAILS"
[ "$FAILS" -eq 0 ]
