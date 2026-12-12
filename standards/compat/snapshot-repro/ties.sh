#!/usr/bin/env bash
# Same-second events: does strfry export order depend on insertion order? Ports 18611-18612.
# Usage: STRFRY_BINARY=<strfry> NAK_BINARY=<nak> STRFRY_CONF_TEMPLATE=<upstream strfry.conf> ./ties.sh
# Writes only to a fresh mktemp directory and stops every process it starts. Results: results.txt.
set -u; exec </dev/null
D=$(cd "$(dirname "$0")" && pwd); W="$(mktemp -d)"; echo "work dir: $W"
S=${STRFRY_BINARY:?set STRFRY_BINARY}
NAK=${NAK_BINARY:?set NAK_BINARY}
TPL=${STRFRY_CONF_TEMPLATE:?set STRFRY_CONF_TEMPLATE to an upstream strfry.conf}
waitp(){ for _ in $(seq 1 50); do nc -z 127.0.0.1 "$1" 2>/dev/null && return 0; sleep 0.2; done; return 1; }
mk(){ mkdir -p "$W/$1/db"; sed -e "s#^db = .*#db = \"$W/$1/db/\"#" -e "s#^\( *\)port = 7777#\1port = $2#" \
  -e "s#^\( *\)rejectEventsOlderThanSeconds = .*#\1rejectEventsOlderThanSeconds = 3153600000#" "$TPL" > "$W/$1/strfry.conf"; }
K=$("$NAK" key generate)
for i in $(seq 1 20); do "$NAK" event --sec "$K" -k 2003 --ts 1790000000 -c "tie $i" < /dev/null 2>/dev/null; done > "$W/ev.jsonl"
mk A 18611; mk B 18612
"$S" --config="$W/A/strfry.conf" relay > "$W/A.log" 2>&1 & pa=$!
"$S" --config="$W/B/strfry.conf" relay > "$W/B.log" 2>&1 & pb=$!
waitp 18611; waitp 18612
while read -r l; do echo "$l" | "$NAK" event ws://127.0.0.1:18611 > /dev/null 2>&1; done < "$W/ev.jsonl"
awk '{a[NR]=$0} END{for(i=NR;i>0;i--)print a[i]}' "$W/ev.jsonl" | while read -r l; do echo "$l" | "$NAK" event ws://127.0.0.1:18612 > /dev/null 2>&1; done
for n in A B; do "$S" --config="$W/$n/strfry.conf" export 2>/dev/null > "$W/$n.export.jsonl"; done
kill $pa $pb; wait $pa $pb 2>/dev/null
for n in A B; do echo "$n: lines=$(wc -l < "$W/$n.export.jsonl" | tr -d ' ') raw_sha=$(shasum -a 256 "$W/$n.export.jsonl" | cut -c1-16) sorted_sha=$(sort "$W/$n.export.jsonl" | shasum -a 256 | cut -c1-16)"; done
python3 -I -c '
import json,hashlib
def key(l): e=json.loads(l); return (e["created_at"], e["id"])
for n in "AB":
    ls=open("'"$W"'/%s.export.jsonl"%n,"rb").read().splitlines(keepends=True)
    ls.sort(key=key)
    print(n,"sorted by (created_at,id) sha:",hashlib.sha256(b"".join(ls)).hexdigest()[:16])'
