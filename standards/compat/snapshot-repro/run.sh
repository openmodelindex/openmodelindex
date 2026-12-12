#!/usr/bin/env bash
# Are strfry exports of the same event set byte-identical across nodes? Ports 18611-18612.
# Usage: STRFRY_BINARY=<strfry> NAK_BINARY=<nak> STRFRY_CONF_TEMPLATE=<upstream strfry.conf> GEN02=<research gen-events binary> ./run.sh
# Writes only to a fresh mktemp directory and stops every process it starts. Results: results.txt.
set -u; exec </dev/null
D=$(cd "$(dirname "$0")" && pwd); W="$(mktemp -d)"; echo "work dir: $W"
S=${STRFRY_BINARY:?set STRFRY_BINARY}
NAK=${NAK_BINARY:?set NAK_BINARY}
TPL=${STRFRY_CONF_TEMPLATE:?set STRFRY_CONF_TEMPLATE to an upstream strfry.conf}
waitp(){ for _ in $(seq 1 50); do nc -z 127.0.0.1 "$1" 2>/dev/null && return 0; sleep 0.2; done; return 1; }
mk(){ mkdir -p "$W/$1/db"; sed -e "s#^db = .*#db = \"$W/$1/db/\"#" -e "s#^\( *\)port = 7777#\1port = $2#" \
  -e "s#^\( *\)rejectEventsOlderThanSeconds = .*#\1rejectEventsOlderThanSeconds = 3153600000#" "$TPL" > "$W/$1/strfry.conf"; }
${GEN02:?set GEN02 to the research gen-events binary} -n 300 -profile v0.2 -seed 11 > "$W/ev.jsonl"
# A: events published one by one in file order. B: same events published in reverse order with
# whitespace-reformatted JSON. C: synced from B with NIP-77.
mk A 18611; mk B 18612; mk C 18613
"$S" --config="$W/A/strfry.conf" relay > "$W/A.log" 2>&1 & pa=$!
"$S" --config="$W/B/strfry.conf" relay > "$W/B.log" 2>&1 & pb=$!
waitp 18611; waitp 18612
"$NAK" event ws://127.0.0.1:18611 < "$W/ev.jsonl" > /dev/null 2>&1
awk '{a[NR]=$0} END{for(i=NR;i>0;i--)print a[i]}' "$W/ev.jsonl" | python3 -I -c 'import sys,json
for l in sys.stdin: print(json.dumps(json.loads(l), indent=None, separators=(", ", ": ")))' > "$W/ev-rev.jsonl"
"$NAK" event ws://127.0.0.1:18612 < "$W/ev-rev.jsonl" > /dev/null 2>&1
"$S" --config="$W/C/strfry.conf" sync ws://127.0.0.1:18612 --dir down > "$W/C.sync.log" 2>&1
for n in A B C; do "$S" --config="$W/$n/strfry.conf" export 2>/dev/null > "$W/$n.export.jsonl"; done
kill $pa $pb; wait $pa $pb 2>/dev/null
for n in A B C; do
  echo "$n: lines=$(wc -l < "$W/$n.export.jsonl" | tr -d ' ') raw_sha=$(shasum -a 256 "$W/$n.export.jsonl" | cut -c1-16) sorted_sha=$(sort "$W/$n.export.jsonl" | shasum -a 256 | cut -c1-16) first_id=$(head -1 "$W/$n.export.jsonl" | cut -c1-30)"
done
echo "input line identical to A export line (bytes) for first input event: $(grep -cxF "$(head -1 "$W/ev.jsonl")" "$W/A.export.jsonl")"
echo "reformatted input line found verbatim in B export: $(grep -cxF "$(head -1 "$W/ev-rev.jsonl")" "$W/B.export.jsonl")"
# gzip determinism of Python's gzip.open default
python3 -I -c '
import gzip,hashlib,time,io
d=open("'"$W"'/A.export.jsonl","rb").read()
def z(**k):
    b=io.BytesIO()
    with gzip.GzipFile(fileobj=b,mode="wb",**k) as g: g.write(d)
    return hashlib.sha256(b.getvalue()).hexdigest()[:16]
a=z(); time.sleep(1.1); b=z()
print("gzip default mtime: two runs equal =", a==b)
print("gzip mtime=0: two runs equal =", z(mtime=0)==z(mtime=0))'
