#!/usr/bin/env bash
# Scale measurement on an installed OMI node package (not part of the pass/fail suite).
#
#   bash node/tests/scale.sh PREFIX EVENTS_JSONL [BASE_PORT]
#
# EVENTS_JSONL: valid OMI 0.2 events, e.g. from
#   research/experiments/claude/gen-events: go run . -n 10000 -profile v0.2 > events.jsonl
# Measures: verified import through admission, empty-node bootstrap sync,
# 1% two-sided divergence sync, and compares complete ID sets.
set -uo pipefail
exec </dev/null
PREFIX="$1"; EVENTS="$2"; BASE_PORT="${3:-17800}"
ROOT="$(mktemp -d "${TMPDIR:-/tmp}/omi-scale.XXXXXX")"; touch "$ROOT/.omi-scale-root"
omi() { local n="$1"; shift; "$PREFIX/bin/omi" --home "$ROOT/$n" "$@"; }
cleanup() { omi A stop >/dev/null 2>&1; omi B stop >/dev/null 2>&1
  case "$ROOT" in "${TMPDIR:-/tmp}"/omi-scale.*) [ -f "$ROOT/.omi-scale-root" ] && rm -rf "$ROOT" ;; esac; }
trap cleanup EXIT
ids() { "$PREFIX/bin/strfry" --config="$ROOT/$1/strfry.conf" export 2>/dev/null | python3 -c 'import sys,json
print("\n".join(sorted(json.loads(l)["id"] for l in sys.stdin if l.strip())))'; }
t() { local s=$(python3 -c 'import time;print(time.time())'); "$@" > "$ROOT/last.log" 2>&1; local rc=$?
  python3 -c "import time;print('%.1f s (exit %d)' % (time.time()-$s, $rc))"; }

N=$(wc -l < "$EVENTS" | tr -d ' ')
D=$(( N / 100 )); [ "$D" -lt 1 ] && D=1
head -n $(( N - 2*D )) "$EVENTS" > "$ROOT/base.jsonl"
tail -n $(( 2*D )) "$EVENTS" | head -n $D > "$ROOT/onlyA.jsonl"
tail -n $D "$EVENTS" > "$ROOT/onlyB.jsonl"
omi A init --port $((BASE_PORT+1)) >/dev/null; omi A start >/dev/null
omi B init --port $((BASE_PORT+2)) >/dev/null; omi B start >/dev/null
echo "events: $N (divergence $D per side)"
echo "import $(( N - 2*D )) into A through admission: $(t omi A import "$ROOT/base.jsonl")"
echo "  $(tail -2 "$ROOT/last.log" | head -1)"
echo "bootstrap empty B from A (omi sync):          $(t omi B sync --peer ws://127.0.0.1:$((BASE_PORT+1)))"
echo "  $(cat "$ROOT/last.log")"
omi A import "$ROOT/onlyA.jsonl" >/dev/null; omi B import "$ROOT/onlyB.jsonl" >/dev/null
echo "divergence sync ($D each side):               $(t omi B sync --peer ws://127.0.0.1:$((BASE_PORT+1)))"
echo "  $(cat "$ROOT/last.log")"
echo "no-change sync:                               $(t omi B sync --peer ws://127.0.0.1:$((BASE_PORT+1)))"
A=$(ids A | shasum -a 256 | cut -c1-16); B=$(ids B | shasum -a 256 | cut -c1-16)
echo "complete ID sets equal: $([ "$A" = "$B" ] && echo yes || echo NO) ($(ids A | wc -l | tr -d ' ') events)"
echo "db size A: $(du -sh "$ROOT/A/db" | cut -f1)"
echo "export + verified import into a third node:"
omi A export --gzip --out "$ROOT/snap" >/dev/null
omi C init --port $((BASE_PORT+3)) >/dev/null; omi C start >/dev/null
echo "  $(t omi C import "$ROOT"/snap/*.jsonl.gz --manifest "$ROOT"/snap/*.manifest.json)"
omi C stop >/dev/null
