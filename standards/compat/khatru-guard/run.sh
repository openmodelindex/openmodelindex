#!/usr/bin/env bash
# Khatru NIP-77 truncation: baseline vs OnRequest count guard. Ports 18601-18602.
# Usage: STRFRY_BINARY=<strfry> NAK_BINARY=<nak> STRFRY_CONF_TEMPLATE=<upstream strfry.conf> GEN02=<research gen-events binary> ./run.sh
# Writes only to a fresh mktemp directory and stops every process it starts. Results: results.txt.
set -u
exec </dev/null
D=$(cd "$(dirname "$0")" && pwd); W="$(mktemp -d)"; echo "work dir: $W"
S=${STRFRY_BINARY:?set STRFRY_BINARY}
NAK=${NAK_BINARY:?set NAK_BINARY}
TPL=${STRFRY_CONF_TEMPLATE:?set STRFRY_CONF_TEMPLATE to an upstream strfry.conf}
${GEN02:?set GEN02 to the research gen-events binary} -n 150 -profile v0.2 -seed 7 > "$W/events.jsonl"
(cd "$D" && go build -o "$W/khatru-guard" .) || { echo "go build failed"; exit 1; }
waitp(){ for _ in $(seq 1 50); do nc -z 127.0.0.1 "$1" 2>/dev/null && return 0; sleep 0.2; done; return 1; }
mkconf(){ mkdir -p "$W/$1/db"; sed -e "s#^db = .*#db = \"$W/$1/db/\"#" -e "s#^\( *\)port = 7777#\1port = 18602#" \
  -e "s#^\( *\)rejectEventsOlderThanSeconds = .*#\1rejectEventsOlderThanSeconds = 3153600000#" "$TPL" > "$W/$1/strfry.conf"; }
run_case(){ # name, khatru args...
  local name=$1; shift
  "$W/khatru-guard" -addr 127.0.0.1:18601 -db "$W/$name-k" "$@" > "$W/$name-k.log" 2>&1 & local kp=$!
  waitp 18601
  "$NAK" event ws://127.0.0.1:18601 < "$W/events.jsonl" > "$W/$name-pub.log" 2>&1
  mkconf "$name-s"
  "$S" --config="$W/$name-s/strfry.conf" sync ws://127.0.0.1:18601 --dir down > "$W/$name-sync.log" 2>&1; local rc=$?
  local got; got=$("$S" --config="$W/$name-s/strfry.conf" scan '{}' 2>/dev/null | wc -l | tr -d ' ')
  echo "$name: khatru args [$*] sync exit=$rc, strfry holds $got of 150"
  grep -h -E "reconcile complete|NEG-ERR" "$W/$name-sync.log" | cut -c60- | head -2
  kill $kp; wait $kp 2>/dev/null
}
run_case baseline -limit 5
run_case guarded -limit 5 -guard
run_case guarded-bigcap -limit 10 -guard
# nak as the NIP-77 client (khatru -> strfry relay), guarded and unguarded
for g in "" "-guard"; do
  name=nak${g:-plain}
  "$W/khatru-guard" -addr 127.0.0.1:18601 -db "$W/$name-k" -limit 5 $g > "$W/$name-k.log" 2>&1 & kp=$!
  waitp 18601
  "$NAK" event ws://127.0.0.1:18601 < "$W/events.jsonl" > /dev/null 2>&1
  mkconf "$name-s"; "$S" --config="$W/$name-s/strfry.conf" relay > "$W/$name-s.log" 2>&1 & sp=$!
  waitp 18602
  "$NAK" sync ws://127.0.0.1:18601 ws://127.0.0.1:18602 > "$W/$name-sync.log" 2>&1; rc=$?
  sleep 1
  got=$("$S" --config="$W/$name-s/strfry.conf" scan '{}' 2>/dev/null | wc -l | tr -d ' ')
  echo "nak sync khatru(limit 5 $g) -> strfry: exit=$rc, strfry holds $got of 150"
  tail -2 "$W/$name-sync.log" | sed 's/^/    /'
  kill $kp $sp; wait $kp $sp 2>/dev/null
done
