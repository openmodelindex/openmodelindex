#!/usr/bin/env bash
# Scale measurement: two strfry nodes with N shared events and D events unique
# to each side; measure import, bidirectional NIP-77 sync, empty-node bootstrap,
# disk and memory. Requires gen-events (built from gen-events/) on PATH.
#   N=100000 D=500 bash run-scale.sh
source "$(dirname "$0")/lib.sh"
set +e
N="${N:-10000}"; D="${D:-500}"
rm -rf "$WORK"; mkdir -p "$WORK" "$LOG"
gen-events -n "$N" > "$WORK/shared.jsonl"
gen-events -n "$D" -start "$N" > "$WORK/onlyA.jsonl"
gen-events -n "$D" -start $((N + D)) > "$WORK/onlyB.jsonl"
echo "N=$N D=$D jsonl_bytes=$(wc -c < "$WORK/shared.jsonl" | tr -d ' ')"
strfry_conf A; strfry_conf B; strfry_conf C
t() { local s; s=$(python3 -c 'import time;print(time.time())'); "$@"; python3 -c "import time;print(f'{time.time()-$s:.2f}s')"; }
echo "import A (note: import bypasses the plugin): $(t sh -c "cat '$WORK/shared.jsonl' '$WORK/onlyA.jsonl' | '$STRFRY' --config='$WORK/A/strfry.conf' import >'$LOG/impA.log' 2>&1")"
echo "import B: $(t sh -c "cat '$WORK/shared.jsonl' '$WORK/onlyB.jsonl' | '$STRFRY' --config='$WORK/B/strfry.conf' import >'$LOG/impB.log' 2>&1")"
grep -h -i "plugin\|added\|reject" "$LOG/impA.log" | tail -2
start_strfry A; start_strfry B
echo "A=$(count_of A) B=$(count_of B)"
echo "sync both (B initiates): $(t sync_both B A)"
grep -h -E "reconcile complete|transfer stats" "$LOG/sync.log" | tail -2
echo "after: A=$(count_of A) B=$(count_of B) equal=$([ "$(digest_of A)" = "$(digest_of B)" ] && echo yes || echo no)"
: > "$LOG/sync.log"
echo "no-op resync: $(t sync_both B A)"; grep -h -E "transfer stats" "$LOG/sync.log" | tail -1
start_strfry C
: > "$LOG/sync.log"
echo "empty C bootstrap from A: $(t sync_both C A) C=$(count_of C)"; grep -h -E "transfer stats" "$LOG/sync.log" | tail -1
for n in A B C; do printf '  %s rss_kb=%s db=%s\n' "$n" "$(ps -o rss= -p "$(cat "$WORK/$n/pid")" | tr -d ' ')" "$(du -sh "$WORK/$n/db" | cut -f1)"; done
for n in A B C; do stop_node $n; done
