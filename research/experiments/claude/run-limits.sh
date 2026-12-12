#!/usr/bin/env bash
# Edge cases of existing relay defaults that matter for OMI:
#  L1 strfry's default rejectEventsOlderThanSeconds (3 years) drops historical records.
#  L2 Khatru's NIP-77 handler queries at most maxQueryLimit*20 events, so a sync
#     against a large Khatru store is silently incomplete.
#  L3 strfry negentropy.maxSyncEvents returns NEG-ERR instead of truncating.
#  L4 Rejected events are offered again on every sync session (no rejection memory).
source "$(dirname "$0")/lib.sh"
set +e
rm -rf "$WORK"; mkdir -p "$WORK" "$LOG"
K=$(nak key generate)

echo "== L1 default strfry age limit"
OLDEST=94608000 strfry_conf F; start_strfry F
OLD=$(publish_listing "$K" F "old-2015" --ts 1420070400)
echo "  2015 event stored with upstream default config: $(ids_of F | grep -qx "$OLD" && echo yes || echo no)"
grep -h "failed" "$LOG/publish.log" | tail -1
stop_node F

echo "== L2 Khatru negentropy cap (limit=5 -> cap 100) with 150 events"
start_khatru D -limit 5
for i in $(seq 1 150); do publish_listing "$K" D "bulk-$i" --ts $((1790000000 + i)) >/dev/null; done
echo "  D holds (paged REQ): $(count_of D)"
start_strfry A
"$STRFRY" --config="$WORK/A/strfry.conf" sync "$(url_of D)" --dir down > "$LOG/L2.sync.log" 2>&1
echo "  A after strfry sync --dir down from D: $(count_of A) (complete would be 150)"
grep -h "reconcile complete" "$LOG/L2.sync.log"
"$STRFRY" --config="$WORK/A/strfry.conf" sync "$(url_of D)" --dir down >> "$LOG/L2.sync.log" 2>&1
echo "  A after a second sync: $(count_of A)"
echo "  created_at range kept [min,max,count]: $("$STRFRY" --config="$WORK/A/strfry.conf" scan '{}' 2>/dev/null | jq -s -c '[min_by(.created_at).created_at, max_by(.created_at).created_at, length]') (published 1790000001..1790000150)"
stop_node D; stop_node A

echo "== L3 strfry maxSyncEvents=50 with 150 events (full-DB sync, then filtered sync)"
rm -rf "$WORK/A"; strfry_conf A; sed -i '' 's/maxSyncEvents = 1000000/maxSyncEvents = 50/' "$WORK/A/strfry.conf"; start_strfry A
for i in $(seq 1 150); do publish_listing "$K" A "bulk-$i" >/dev/null; done
strfry_conf B; start_strfry B
"$STRFRY" --config="$WORK/B/strfry.conf" sync "$(url_of A)" --dir down --filter '{"kinds":[2003]}' > "$LOG/L3.sync.log" 2>&1; echo "  filtered sync exit=$?"
echo "  B after filtered sync: $(count_of B)"; grep -h -i -E "NEG-ERR" "$LOG/L3.sync.log" | head -1
"$STRFRY" --config="$WORK/B/strfry.conf" sync "$(url_of A)" --dir down >> "$LOG/L3.sync.log" 2>&1; echo "  full-DB sync exit=$?"
echo "  B after full-DB sync: $(count_of B) (full-DB sync uses the precomputed tree, limit not applied)"
stop_node A; stop_node B

echo "== L5 strfry import bypasses the write policy plugin"
rm -rf "$WORK/A"; strfry_conf A
nak event --sec "$K" -k 1 -c "not an OMI kind" | "$STRFRY" --config="$WORK/A/strfry.conf" import 2>&1 | grep -h "Processed" | sed 's/^.*INFO| /  /'

echo "== L4 rejection memory"
rm -rf "$WORK/A" "$WORK/B"
start_strfry A; start_strfry B "$(nak key public "$K")"
publish_listing "$K" A "rejected-by-B" >/dev/null
for r in 1 2 3; do sync_both A B; done
echo "  B rejections of the same event over 3 sync sessions: $(grep -c 'author not accepted' "$LOG/B.relay.log")"
stop_node A; stop_node B
