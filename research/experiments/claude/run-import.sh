#!/usr/bin/env bash
# Metadata-only import of one artifact from OpenFace and 6529 into two
# independent OMI test nodes, replication between them, and association by
# file SHA-256. Inputs: OF_CATALOG, K_INDEX, K_MANIFEST (paths), see CLAUDE-TESTS.md.
source "$(dirname "$0")/lib.sh"
set +e
rm -rf "$WORK"; mkdir -p "$WORK" "$LOG"
K1=$(nak key generate); K2=$(nak key generate)   # two independent importers
start_strfry A; start_strfry B
python3 -I "$HERE/import-archives.py" openface "$OF_CATALOG" microsoft/VibeVoice-1.5B > "$WORK/of.jsonl"
python3 -I "$HERE/import-archives.py" 6529 "$K_MANIFEST" "$K_INDEX" vibevoice-1.5b > "$WORK/k.jsonl"
echo "template sizes: openface=$(wc -c < "$WORK/of.jsonl") bytes, 6529=$(wc -c < "$WORK/k.jsonl") bytes"
while read -r ev; do echo "$ev" | nak event --sec "$K1" "$(url_of A)" 2>>"$LOG/publish.log" | jq -r '"A accepted " + .id[0:12] + " kind " + (.kind|tostring)'; done < "$WORK/of.jsonl"
while read -r ev; do echo "$ev" | nak event --sec "$K2" "$(url_of B)" 2>>"$LOG/publish.log" | jq -r '"B accepted " + .id[0:12] + " kind " + (.kind|tostring)'; done < "$WORK/k.jsonl"
sync_both A B
report A; report B
echo "-- association on node B (local data only):"
"$STRFRY" --config="$WORK/B/strfry.conf" scan '{"kinds":[2003,7864]}' 2>/dev/null | python3 -I "$HERE/associate.py"
stop_node A; stop_node B
