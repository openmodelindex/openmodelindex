#!/bin/sh
# Generate N valid OMI 0.2 synthetic events (signed, deterministic for a seed) with the
# research generator in research/experiments/claude/gen-events. Needs Go. Nothing is committed.
#
#   sh node/tests/ci/gen-events.sh N OUT.jsonl [SEED]
set -eu
N="$1"; OUT="$2"; SEED="${3:-1}"
REPO="$(cd "$(dirname "$0")/../../.." && pwd)"
BIN="${GEN_EVENTS_BIN:-${TMPDIR:-/tmp}/omi-gen-events}"
if [ ! -x "$BIN" ]; then
  ( cd "$REPO/research/experiments/claude/gen-events" && go build -o "$BIN" . )
fi
"$BIN" -n "$N" -profile v0.2 -seed "$SEED" > "$OUT"
echo "generated $(wc -l < "$OUT" | tr -d ' ') events in $OUT"
