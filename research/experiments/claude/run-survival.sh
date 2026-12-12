#!/usr/bin/env bash
# OMI replication and survival experiment (ROADMAP.md section 2), using
# unmodified strfry for nodes A, B, C, E and the experimental Khatru node for D.
# All traffic stays on 127.0.0.1. All model metadata is synthetic.
#
#   STRFRY_CONF_TEMPLATE=/path/to/strfry/strfry.conf OMI_WORK=/tmp/omi bash run-survival.sh
source "$(dirname "$0")/lib.sh"
set +e

PASS=0; FAIL=0
check() { # check "description" actual expected
  if [ "$2" = "$3" ]; then PASS=$((PASS+1)); echo "  PASS $1 ($2)"; else FAIL=$((FAIL+1)); echo "  FAIL $1 (got '$2', want '$3')"; fi
}
same_set() { [ "$(digest_of "$1")" = "$(digest_of "$2")" ] && echo yes || echo no; }
has() { ids_of "$1" | grep -qx "$2" && echo yes || echo no; }

rm -rf "$WORK"; mkdir -p "$WORK" "$LOG"
KA=$(nak key generate); KB=$(nak key generate); KC=$(nak key generate); KD=$(nak key generate); KEVIL=$(nak key generate)
PEVIL=$(nak key public "$KEVIL")

echo "== S0 start A, B, C (strfry). C blocks one author by local policy."
start_strfry A; start_strfry B; start_strfry C "$PEVIL"

round() { sync_both B A; sync_both B C; sync_both B A; }   # topology A-B-C, B drives sync

echo "== S1 unique listings on each node, then converge"
for i in 1 2 3 4; do publish_listing "$KA" A "a-model-$i" >/dev/null; publish_listing "$KB" B "b-model-$i" >/dev/null; publish_listing "$KC" C "c-model-$i" >/dev/null; done
TARGET=$(ids_of A | head -1)
nak event --sec "$KB" -k 1985 -c "Compared complete file manifest to pinned upstream (synthetic test)" \
  -t L=org.openmodelindex -t l="origin_match;org.openmodelindex" -t e="$TARGET" -t result=confirmed \
  -t observed_at="$(date +%s)" "$(url_of B)" >/dev/null 2>>"$LOG/publish.log"
round
for n in A B C; do report $n; done
check "A=B after sync" "$(same_set A B)" yes
check "B=C after sync" "$(same_set B C)" yes
check "13 events on C" "$(count_of C)" 13

echo "== S2 partition C; same-second, old and out-of-order events; reconnect"
T=$(date +%s)
publish_listing "$KC" C "c-same-second-1" --ts "$T" >/dev/null
publish_listing "$KC" C "c-same-second-2" --ts "$T" >/dev/null
OLD=$(publish_listing "$KC" C "c-old-2015" --ts 1420070400)
publish_listing "$KA" A "a-same-second-1" --ts "$T" >/dev/null
publish_listing "$KA" A "a-same-second-2" --ts "$T" >/dev/null
# Author A publishes a listing on A, and its withdrawal on C (withdrawal arrives before target).
LATE=$(publish_listing "$KA" A "a-later-withdrawn")
WD=$(nak event --sec "$KA" -k 1985 -c "withdrawn by author (synthetic)" -t L=org.openmodelindex \
  -t l="withdrawn;org.openmodelindex" -t e="$LATE" "$(url_of C)" 2>>"$LOG/publish.log" | jq -r .id)
# Correction: A supersedes its own earlier listing, published on C.
CORR=$(publish_listing "$KA" C "a-model-1-corrected" -t e="$TARGET" -t supersedes="$TARGET")
sync_both B A   # only A-B during partition
check "C lacks A's partition events" "$(has C "$LATE")" no
check "A lacks C's old event" "$(has A "$OLD")" no
round
for n in A B C; do report $n; done
check "union A=C after reconnect" "$(same_set A C)" yes
check "old (2015) event reached A" "$(has A "$OLD")" yes
check "withdrawal before target: both present on A" "$(has A "$WD")$(has A "$LATE")" yesyes
check "correction present on B" "$(has B "$CORR")" yes
check "21 events after partition" "$(count_of A)" 21

echo "== S3 invalid input and independent policy"
# Tampered content keeps the original id/sig: must fail NIP-01 verification.
nak event --sec "$KA" -k 2003 -c orig -t title=t -t x="$(head -c 20 /dev/urandom | xxd -p)" -t t=omi-v0 \
  | jq -c '.content="tampered"' > "$WORK/tampered.json"
TAMP=$(jq -r .id "$WORK/tampered.json")
cat "$WORK/tampered.json" | nak event "$(url_of A)" > "$LOG/tampered.out" 2>&1
check "tampered event rejected" "$(has A "$TAMP")" no
BADX=$(nak event --sec "$KA" -k 2003 -c bad -t title=bad -t x=NOT-A-HASH -t t=omi-v0 "$(url_of A)" 2>>"$LOG/publish.log" | jq -r .id)
check "malformed infohash rejected" "$(has A "$BADX")" no
head -c 70000 /dev/zero | tr '\0' 'a' > "$WORK/big.txt"
BIG=$(nak event --sec "$KA" -k 2003 -c @"$WORK/big.txt" -t title=big -t x="$(head -c 20 /dev/urandom | xxd -p)" -t t=omi-v0 "$(url_of A)" 2>>"$LOG/publish.log" | jq -r .id)
check "oversized event rejected" "$(has A "$BIG")" no
DEL=$(nak event --sec "$KA" -k 5 -e "$TARGET" "$(url_of A)" 2>>"$LOG/publish.log" | jq -r .id)
check "NIP-09 deletion rejected, target kept" "$(has A "$DEL")$(has A "$TARGET")" noyes
# Duplicate publish is harmless.
cat "$WORK/tampered.json" >/dev/null
before=$(count_of B); ids_of A >/dev/null
"$STRFRY" --config="$WORK/A/strfry.conf" scan '{}' 2>/dev/null | nak event "$(url_of B)" >/dev/null 2>&1
check "re-sending all events to B adds nothing" "$(count_of B)" "$before"
# Author blocked only by C's local policy.
EVIL=$(publish_listing "$KEVIL" A "evil-but-valid")
round
check "blocked author present on A and B" "$(has A "$EVIL")$(has B "$EVIL")" yesyes
check "blocked author absent on C (local policy via sync)" "$(has C "$EVIL")" no
round
check "C's rejection did not delete from A/B" "$(has A "$EVIL")$(has B "$EVIL")" yesyes
echo "  C policy rejections logged: $(grep -c 'author not accepted' "$LOG/C.relay.log")"

echo "== S4 remove A permanently"
stop_node A; rm -rf "$WORK/A"
B_ONLY=$(publish_listing "$KB" B "b-after-a-gone")
sync_both B C
check "B and C continue without A (B-only event on C)" "$(has C "$B_ONLY")" yes

echo "== S5 clean D (Khatru, different implementation) joins knowing only C"
start_khatru D -limit 500 -search
nak sync "$(url_of D)" "$(url_of C)" > "$LOG/D.sync.log" 2>&1
report C; report D
check "D obtained C's full admitted set (nak sync)" "$(same_set C D)" yes
D_NEW=$(publish_listing "$KD" D "d-model-search-target")
nak sync "$(url_of D)" "$(url_of C)" >> "$LOG/D.sync.log" 2>&1
sync_both B C
check "D's new record reached B via C" "$(has B "$D_NEW")" yes
SEARCH=$(nak req --search "search target" -k 2003 "$(url_of D)" 2>/dev/null | jq -r .id | head -1)
check "NIP-50 search on D finds its record" "$SEARCH" "$D_NEW"
# strfry-initiated sync against Khatru (cross-implementation, other direction).
C_NEW=$(publish_listing "$KC" C "c-to-d-via-strfry-sync")
"$STRFRY" --config="$WORK/C/strfry.conf" sync "$(url_of D)" --dir both >> "$LOG/sync.log" 2>&1
check "strfry -> Khatru NIP-77 sync" "$(has D "$C_NEW")" yes

echo "== S6 portable snapshot: export from C, restore E offline, reconnect"
"$STRFRY" --config="$WORK/C/strfry.conf" export > "$WORK/snapshot.jsonl" 2>/dev/null
SNAPN=$(wc -l < "$WORK/snapshot.jsonl" | tr -d ' ')
( cd "$WORK" && shasum -a 256 snapshot.jsonl > snapshot.jsonl.sha256 )
BADSIG=0; while read -r line; do echo "$line" | nak verify >/dev/null 2>&1 || BADSIG=$((BADSIG+1)); done < "$WORK/snapshot.jsonl"
check "every snapshot event verifies independently (nak verify)" "$BADSIG" 0
strfry_conf E
"$STRFRY" --config="$WORK/E/strfry.conf" import < "$WORK/snapshot.jsonl" > "$LOG/E.import.log" 2>&1
"$STRFRY" --config="$WORK/E/strfry.conf" import < "$WORK/snapshot.jsonl" >> "$LOG/E.import.log" 2>&1  # idempotent re-import
E_IDS=$("$STRFRY" --config="$WORK/E/strfry.conf" scan '{}' 2>/dev/null | jq -r .id | sort -u | wc -l | tr -d ' ')
check "E restored offline with snapshot count" "$E_IDS" "$SNAPN"
AFTER=$(publish_listing "$KB" B "b-after-snapshot"); sync_both B C
start_strfry E; sync_both E C
check "E recovers post-snapshot record from C" "$(has E "$AFTER")" yes
check "E = C" "$(same_set E C)" yes

echo "== Resources"
for n in B C D E; do p=$(cat "$WORK/$n/pid"); printf '  %s rss_kb=%s disk=%s\n' "$n" "$(ps -o rss= -p "$p" | tr -d ' ')" "$(du -sh "$WORK/$n" | cut -f1)"; done

for n in B C D E; do stop_node $n; done
echo "== RESULT pass=$PASS fail=$FAIL"
