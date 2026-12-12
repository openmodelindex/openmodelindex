#!/usr/bin/env bash
# OMI pilot conformance and survival suite (ROADMAP.md section 2, OPERATOR-PROFILE.md).
#
# Builds the release tarball, installs it into a temporary prefix with install.sh,
# and exercises only the installed package: the `omi` CLI, its scheduler, the
# policy plugin and the pinned strfry/nak it installed. Loopback only.
#
#   bash node/tests/conformance.sh                       # builds strfry from source (slow)
#   STRFRY_BINARY=/path/strfry bash node/tests/conformance.sh   # reuse a pinned strfry build
#   NAK_BINARY=/path/nak ...                             # reuse a pinned nak instead of downloading
#   BASE_PORT=17700 KEEP=1 ...                           # ports; keep the temp directory for inspection
#
# Exit status 0 only if every check passes. Results are printed as PASS/FAIL lines.
set -uo pipefail
exec </dev/null   # nak reads stdin when it is not a terminal; never inherit an open pipe

NODE="$(cd "$(dirname "$0")/.." && pwd)"
BASE_PORT="${BASE_PORT:-17700}"
ROOT="$(mktemp -d "${TMPDIR:-/tmp}/omi-conformance.XXXXXX")"
touch "$ROOT/.omi-conformance-root"
PREFIX="$ROOT/prefix"
PASS=0; FAIL=0; FAILED=()

cleanup() {
  for h in "$ROOT"/homes/*; do [ -f "$h/omi.conf" ] && "$PREFIX/bin/omi" --home "$h" stop >/dev/null 2>&1; done
  [ -n "${FOREIGN_PID:-}" ] && kill "$FOREIGN_PID" 2>/dev/null
  [ -n "${LOOP_PID:-}" ] && kill "$LOOP_PID" 2>/dev/null
  [ -n "${LOCK_PID:-}" ] && kill "$LOCK_PID" 2>/dev/null
  [ -n "${SERVE_PID:-}" ] && kill "$SERVE_PID" 2>/dev/null
  if [ "${KEEP:-0}" = 1 ]; then echo "kept $ROOT"; return; fi
  # Safe cleanup: only the directory this run created, identified by its marker file.
  case "$ROOT" in "${TMPDIR:-/tmp}"/omi-conformance.*) [ -f "$ROOT/.omi-conformance-root" ] && rm -rf "$ROOT" ;; esac
}
trap cleanup EXIT

sha() { if command -v sha256sum >/dev/null; then sha256sum | cut -c1-16; else shasum -a 256 | cut -c1-16; fi; }
# GNU coreutils `timeout` is missing on older macOS; fall back to perl's alarm (same exit on expiry: killed).
with_timeout() { if command -v timeout >/dev/null; then timeout "$@"; else perl -e 'alarm shift; exec @ARGV or die' "$@"; fi; }
check() { # name actual expected
  if [ "$2" = "$3" ]; then PASS=$((PASS+1)); echo "  PASS $1"; else FAIL=$((FAIL+1)); FAILED+=("$1"); echo "  FAIL $1 (got '$2', want '$3')"; fi
}
section() { echo "== $*"; }

port() { case "$1" in A) echo $((BASE_PORT+1));; B) echo $((BASE_PORT+2));; C) echo $((BASE_PORT+3));; D) echo $((BASE_PORT+4));; E) echo $((BASE_PORT+5));; F) echo $((BASE_PORT+6));; X) echo $((BASE_PORT+7));; esac; }
url() { echo "ws://127.0.0.1:$(port "$1")"; }
omi() { local n="$1"; shift; "$PREFIX/bin/omi" --home "$ROOT/homes/$n" "$@"; }
ids() { "$PREFIX/bin/strfry" --config="$ROOT/homes/$1/strfry.conf" scan '{}' 2>/dev/null | python3 -c 'import sys,json
for l in sys.stdin:
    l=l.strip()
    if l.startswith("{"): print(json.loads(l)["id"])' | sort -u; }
digest() { ids "$1" | sha; }
count() { ids "$1" | wc -l | tr -d ' '; }
has() { ids "$1" | grep -qx "$2" && echo yes || echo no; }
same() { [ "$(digest "$1")" = "$(digest "$2")" ] && echo yes || echo no; }
tmpl() { python3 "$NODE/tests/make_template.py" "$@"; }
pub() { local n="$1"; shift; tmpl listing "$@" | omi "$n" publish - 2>&1 | sed -n 's/^published \([0-9a-f]*\).*/\1/p'; }
newnode() { omi "$1" init --port "$(port "$1")" --name "test-$1" >/dev/null && omi "$1" start >/dev/null; }

# ------------------------------------------------------------------ package
section "P package build and install"
TARBALL="$(sh "$NODE/scripts/package.sh" "$ROOT/dist")"
check "tarball built" "$([ -s "$TARBALL" ] && echo yes)" yes
( cd "$ROOT/dist" && { sha256sum -c "$(basename "$TARBALL").sha256" 2>/dev/null || shasum -a 256 -c "$(basename "$TARBALL").sha256"; } >/dev/null 2>&1 ) && SUM=ok || SUM=bad
check "tarball checksum file verifies" "$SUM" ok
mkdir -p "$ROOT/unpack" && tar xzf "$TARBALL" -C "$ROOT/unpack"
PKG="$(ls -d "$ROOT"/unpack/omi-node-*)"
ARGS=(--prefix "$PREFIX")
[ -n "${STRFRY_BINARY:-}" ] && ARGS+=(--strfry-binary "$STRFRY_BINARY")
[ -n "${NAK_BINARY:-}" ] && ARGS+=(--nak-binary "$NAK_BINARY")
sh "$PKG/install.sh" "${ARGS[@]}" > "$ROOT/install.log" 2>&1; check "install.sh succeeds" "$?" 0
check "installed omi runs" "$("$PREFIX/bin/omi" --version 2>&1 | cut -d' ' -f1)" omi
# From here on, tools come only from the installed prefix.
export PATH="$PREFIX/bin:/usr/bin:/bin"
export OMI_NAK="$PREFIX/bin/nak" OMI_STRFRY="$PREFIX/bin/strfry"
mkdir -p "$ROOT/homes"
sh "$PKG/install.sh" --prefix / >/dev/null 2>&1; check "install.sh refuses unsafe prefix /" "$?" 1

section "U unit tests from the package"
( cd "$PKG" && python3 -m unittest discover -s tests -p 'test_*.py' ) > "$ROOT/unit.log" 2>&1
check "validator unit tests (fixtures)" "$?" 0

# ------------------------------------------------------------------ init safety
section "I init and configuration safety"
newnode A; check "doctor passes on a new node" "$(omi A doctor >/dev/null 2>&1; echo $?)" 0
check "init refuses existing node" "$(omi A init --port 1 >/dev/null 2>&1; echo $?)" 1
# GNU stat first: GNU `stat -f` means file-system status and would print junk before failing.
check "keys dir is private" "$(stat -c '%a' "$ROOT/homes/A/keys" 2>/dev/null || stat -f '%Lp' "$ROOT/homes/A/keys")" 700
check "NIP-11 advertises 1,11,77" "$(python3 -c 'import json,urllib.request as u;r=u.Request("http://127.0.0.1:'"$(port A)"'",headers={"Accept":"application/nostr+json"});print(json.load(u.urlopen(r))["supported_nips"])')" "[1, 11, 77]"
check "ws:// peer on non-loopback refused" "$(omi A peer add ws://203.0.113.5:7777 >/dev/null 2>&1; echo $?)" 1
check "peer with credentials refused" "$(omi A peer add wss://u:p@example.invalid >/dev/null 2>&1; echo $?)" 1
check "self as peer refused" "$(omi A peer add "$(url A)" >/dev/null 2>&1; echo $?)" 1

# ------------------------------------------------------------------ fixtures on every ingestion path
section "F fixtures through every ingestion path"
VALID="$ROOT/valid-ids.txt"
python3 -c 'import json,sys;e=json.load(open(sys.argv[1]));[print(c["id"]) for c in e["cases"].values() if c["valid"]]' "$PKG/fixtures/expected.json" | sort -u > "$VALID"
NVALID=$(wc -l < "$VALID" | tr -d ' ')
# F1 snapshot import path (omi import, no manifest)
newnode F
omi F import "$PKG/fixtures/events.jsonl" > "$ROOT/F-import.log" 2>&1; RC=$?
check "import of mixed fixtures reports PARTIAL (exit 2)" "$RC" 2
check "import admitted exactly the valid fixtures" "$(ids F | sha)" "$(sha < "$VALID")"
# F2 raw relay path: upload every line directly to the relay, bypassing omi's pre-checks.
# The duplicate-JSON-key line is excluded: strfry answers it with a NOTICE, not an OK, and
# `strfry upload` then waits forever (upstream tool behavior; omi import pre-filters it).
newnode B
grep -v '"content":"duplicate key"' "$PKG/fixtures/events.jsonl" > "$ROOT/no-dup.jsonl"
with_timeout 120 "$PREFIX/bin/strfry" --config="$ROOT/homes/B/strfry.conf" upload "$(url B)" < "$ROOT/no-dup.jsonl" > "$ROOT/B-upload.log" 2>&1
check "raw WebSocket upload admitted exactly the valid fixtures" "$(ids B | sha)" "$(sha < "$VALID")"
# F3 sync path: a foreign relay without the OMI plugin holds every fixture.
# nofiles: strfry's default (1000000) exceeds the hard open-files limit in many containers, and
# on Linux strfry then refuses to start (macOS clamps it instead).
mkdir -p "$ROOT/foreign/db"
cat > "$ROOT/foreign/strfry.conf" <<EOF
db = "$ROOT/foreign/db/"
relay { bind = "127.0.0.1"
        port = $(port X)
        nofiles = 4096 }
events { rejectEventsOlderThanSeconds = 3153600000
         rejectEventsNewerThanSeconds = 999999999 }
EOF
"$PREFIX/bin/strfry" --config="$ROOT/foreign/strfry.conf" import --no-verify < "$PKG/fixtures/events.jsonl" > "$ROOT/foreign-import.log" 2>&1
"$PREFIX/bin/strfry" --config="$ROOT/foreign/strfry.conf" relay > "$ROOT/foreign.log" 2>&1 & FOREIGN_PID=$!
sleep 1
FOREIGN_VALID=$(comm -12 <("$PREFIX/bin/strfry" --config="$ROOT/foreign/strfry.conf" scan '{}' 2>/dev/null | python3 -c 'import sys,json
for l in sys.stdin:
    l=l.strip()
    if l.startswith("{"): print(json.loads(l)["id"])' | sort -u) "$VALID" | wc -l | tr -d ' ')
# strfry's own import may skip a fixture or two that OMI considers valid; require a real set, not an empty one.
check "foreign relay holds valid fixtures (non-empty comparison set)" "$([ "$FOREIGN_VALID" -gt 0 ] && echo yes || echo no)" yes
check "foreign relay is running" "$(kill -0 "$FOREIGN_PID" 2>/dev/null && echo yes || echo no)" yes
newnode C
omi C sync --peer "$(url X)" > "$ROOT/C-foreign-sync.log" 2>&1
check "sync from a non-OMI relay admitted only valid fixtures" "$(comm -23 <(ids C) "$VALID" | wc -l | tr -d ' ')" 0
check "...and every valid fixture the foreign relay holds" "$(comm -12 <(ids C) "$VALID" | wc -l | tr -d ' ')" "$FOREIGN_VALID"
check "sync status reports policy differences, not success" "$(grep -c 'complete-with-policy-differences' "$ROOT/C-foreign-sync.log")" 1
kill "$FOREIGN_PID"; FOREIGN_PID=""
for n in A B C F; do omi $n stop >/dev/null; done
rm -rf "$ROOT/homes/A" "$ROOT/homes/B" "$ROOT/homes/C" "$ROOT/homes/F"

# ------------------------------------------------------------------ survival
section "S1 three nodes A-B-C converge (B schedules sync with A and C)"
for n in A B C; do newnode $n; omi $n key new >/dev/null; done
omi B peer add "$(url A)" >/dev/null; omi B peer add "$(url C)" >/dev/null
for i in 1 2 3; do pub A "a-model-$i" >/dev/null; pub B "b-model-$i" >/dev/null; pub C "c-model-$i" >/dev/null; done
A1=$(ids A | head -1)
tmpl label origin_match "$A1" | omi B publish - >/dev/null 2>&1
omi B sync > "$ROOT/S1.log" 2>&1; check "omi sync exit 0" "$?" 0
omi B sync >> "$ROOT/S1.log" 2>&1
check "A = B" "$(same A B)" yes
check "B = C" "$(same B C)" yes
check "10 events everywhere" "$(count C)" 10
check "status shows complete" "$(omi B status --json | python3 -c 'import json,sys;print(sorted({p["last_status"] for p in json.load(sys.stdin)["peers"].values()}))')" "['complete']"

section "S2 partition, same-second, historical and out-of-order events"
T=$(( $(date +%s) - 5 ))
pub C c-same-1 --ts $T >/dev/null; pub C c-same-2 --ts $T >/dev/null
OLD=$(pub C c-from-2015 --ts 1420070400)
pub A a-same-1 --ts $T >/dev/null; pub A a-same-2 --ts $T >/dev/null
# Same author on two nodes: A's key imported on C publishes a withdrawal before C has the target.
LATE=$(pub A a-later-withdrawn)
cp "$ROOT/homes/A/keys/author.key" "$ROOT/akey"; chmod 600 "$ROOT/akey"
mv "$ROOT/homes/C/keys/author.key" "$ROOT/ckey"; mv "$ROOT/homes/C/keys/author.pub" "$ROOT/cpub"
omi C key import < "$ROOT/akey" >/dev/null
WD=$(tmpl label withdrawn "$LATE" | omi C publish - 2>&1 | sed -n 's/^published \([0-9a-f]*\).*/\1/p')
CORR=$(pub C a-model-1-corrected --supersedes "$A1")
rm "$ROOT/homes/C/keys/author.key" "$ROOT/homes/C/keys/author.pub"; mv "$ROOT/ckey" "$ROOT/homes/C/keys/author.key"; mv "$ROOT/cpub" "$ROOT/homes/C/keys/author.pub"
omi B sync --peer "$(url A)" >/dev/null 2>&1
check "C lacks A's partition-time listing" "$(has C "$LATE")" no
check "A lacks C's 2015 listing" "$(has A "$OLD")" no
omi B sync --force >/dev/null 2>&1; omi B sync --force >/dev/null 2>&1
check "union A = C after reconnect" "$(same A C)" yes
check "2015 listing retained and replicated" "$(has A "$OLD")" yes
check "withdrawal published before its target: both present" "$(has A "$WD")$(has A "$LATE")" yesyes
check "same-author correction replicated" "$(has B "$CORR")" yes
check "show marks the withdrawal as by the author" "$(omi A show "$LATE" | grep -c 'withdrawn=confirmed')" 1
check "show reports supersession" "$(omi A show "$CORR" | grep -c '^supersedes')" 1

section "S3 independent policy: C blocks B's author"
PB=$(omi B key show)
printf '[policy]\nallow_authors =\nblock_authors = %s\ndeny_ids_file = deny-ids.txt\n' "$PB" > "$ROOT/homes/C/policy.conf"
BX=$(pub B b-blocked-by-c)
omi B sync --force > "$ROOT/S3.log" 2>&1; RC=$?
check "B has its own listing" "$(has B "$BX")" yes
check "C did not admit the blocked author" "$(has C "$BX")" no
check "B reports policy difference with C (exit 0)" "$(grep -c "$(url C).*complete-with-policy-differences" "$ROOT/S3.log")/$RC" 1/0
omi B sync --force >/dev/null 2>&1
check "A still holds it after more rounds (no remote deletion)" "$(has A "$BX")" yes
check "C logged the rejection" "$(grep -c "$BX" "$ROOT/homes/C/logs/rejected.log" | awk '{print ($1>0)?"yes":"no"}')" yes
printf '[policy]\nallow_authors =\nblock_authors =\ndeny_ids_file = deny-ids.txt\n' > "$ROOT/homes/C/policy.conf"
omi B sync --force >/dev/null 2>&1
check "after C lifts the block, the listing is admitted on the next sync" "$(has C "$BX")" yes

section "S4 operator removal is local and never re-admitted"
RM=$(ids C | head -1)
omi C remove "$RM" --reason "conformance test" >/dev/null
omi B sync --force >/dev/null 2>&1
check "removed event stays absent on C after sync" "$(has C "$RM")" no
check "removed event still on A and B" "$(has A "$RM")$(has B "$RM")" yesyes

section "S5 A is destroyed; B and C continue"
omi A stop >/dev/null; rm -rf "$ROOT/homes/A"
omi B peer remove "$(url A)" >/dev/null
BN=$(pub B b-after-a-gone)
omi B sync --force >/dev/null 2>&1
check "B-only listing reached C without A" "$(has C "$BN")" yes

section "S6 new node D knows only C, recovers the index and contributes back"
newnode D; omi D key new >/dev/null; omi D peer add "$(url C)" >/dev/null
omi D sync > "$ROOT/S6.log" 2>&1
check "D = C after one sync" "$(same C D)" yes
DN=$(pub D d-new-listing)
omi D sync --force >/dev/null 2>&1; omi B sync --force >/dev/null 2>&1
check "D's listing reached B through C" "$(has B "$DN")" yes
check "local search on D finds by title" "$(omi D search d-new-listing --json | python3 -c 'import json,sys;print(len(json.load(sys.stdin)))')" 1

section "S7 snapshot: export, verify, offline restore, corruption, reconnect"
omi C export --gzip --out "$ROOT/snap" > "$ROOT/S7.log" 2>&1
SNAP=$(ls "$ROOT"/snap/*.jsonl.gz); MAN=$(ls "$ROOT"/snap/*.manifest.json)
check "manifest has no secrets or paths" "$(grep -c -E 'key|home|/' "$MAN" | tr -d ' ')" 0
newnode E
gzip -dc "$SNAP" > "$ROOT/snap/plain.jsonl"
python3 - "$ROOT/snap/plain.jsonl" <<'EOF'
import sys
p = sys.argv[1]; b = bytearray(open(p, "rb").read()); b[200] = ord("Z") if b[200] != ord("Z") else ord("Y")
open(p + ".corrupt", "wb").write(b)
EOF
omi E import "$ROOT/snap/plain.jsonl.corrupt" --manifest "$MAN" > "$ROOT/S7c.log" 2>&1; RC=$?
check "corrupted snapshot refused with manifest" "$RC/$(count E)" 1/0
omi E import "$SNAP" --manifest "$MAN" > "$ROOT/S7i.log" 2>&1; check "verified import exit 0" "$?" 0
check "E restored offline = C at export time" "$(ids E | sha)" "$(gzip -dc "$SNAP" | python3 -c 'import sys,json
print("\n".join(sorted(json.loads(l)["id"] for l in sys.stdin if l.strip())))' | sha)"
omi E import "$SNAP" --manifest "$MAN" >/dev/null 2>&1; check "re-import is idempotent" "$?/$(same E E)" 0/yes
AFTER=$(pub B b-after-snapshot); omi B sync --force >/dev/null 2>&1
omi E peer add "$(url C)" >/dev/null; omi E sync >/dev/null 2>&1
check "E recovers post-snapshot listing" "$(has E "$AFTER")" yes
check "E = C" "$(same E C)" yes
head -c 70000 /dev/zero | tr '\0' 'x' > "$ROOT/snap/huge-line.jsonl"
omi E import "$ROOT/snap/huge-line.jsonl" > "$ROOT/S7h.log" 2>&1; check "oversized snapshot line refused" "$?" 1

section "S8 scheduler: failures, backoff, recovery and loop mode"
omi D peer add "ws://127.0.0.1:$((BASE_PORT+9))" >/dev/null
omi D sync > "$ROOT/S8.log" 2>&1; RC=$?
check "unreachable peer: round exits 2" "$RC" 2
check "unreachable peer recorded as failed with backoff" "$(omi D status --json | python3 -c 'import json,sys,time
s=json.load(sys.stdin)["peers"]["ws://127.0.0.1:'"$((BASE_PORT+9))"'"]
print(s["last_status"], s["failures"], s["next_attempt"]>time.time())')" "failed 1 True"
omi D sync > "$ROOT/S8b.log" 2>&1
check "next round skips the peer during backoff" "$(grep -c 'skipped (backing off' "$ROOT/S8b.log")" 1
check "healthy peer still synced in the same round" "$(grep -c "$(url C).*complete" "$ROOT/S8b.log")" 1
omi D peer remove "ws://127.0.0.1:$((BASE_PORT+9))" >/dev/null
sed -i.bak -e 's/^interval = .*/interval = 2/' -e 's/^jitter = .*/jitter = 1/' "$ROOT/homes/D/omi.conf"
"$PREFIX/bin/omi" --home "$ROOT/homes/D" sync --loop --quiet > "$ROOT/S8loop.log" 2>&1 & LOOP_PID=$!
LOOPN=$(pub C c-during-loop)
sleep 8; kill "$LOOP_PID"; wait "$LOOP_PID" 2>/dev/null; LOOP_PID=""
check "loop mode ran several rounds" "$(grep -c '"peer"' "$ROOT/homes/D/logs/sync.log" | awk '{print ($1>=4)?"yes":"no"}')" yes
check "loop mode picked up a new listing" "$(has D "$LOOPN")" yes

section "S9 related versus matching packages"
W=$(python3 -c 'import os;print(os.urandom(32).hex())')
P1=$(pub D pkg-torrent --weights "$W"); P2=$(pub D pkg-ipfs --kind 7864 --weights "$W")
check "show lists shared weights as related, not equivalent" "$(omi D show "$P1" | grep -c 'related package (1 shared weight digest')" 1
check "search by sha256 finds both packages" "$(omi D search --sha256 "$W" --json | python3 -c 'import json,sys;print(len(json.load(sys.stdin)))')" 2

section "S10 concurrency guards and deterministic snapshots"
python3 -c 'import fcntl,os,sys,time
fd=os.open(sys.argv[1],os.O_RDWR|os.O_CREAT,0o600); fcntl.flock(fd,fcntl.LOCK_EX); open(sys.argv[2],"w").close(); time.sleep(30)' \
  "$ROOT/homes/D/state/sync.lock" "$ROOT/lock-held" & LOCK_PID=$!
for _ in $(seq 1 50); do [ -f "$ROOT/lock-held" ] && break; sleep 0.1; done
omi D sync > "$ROOT/S10lock.log" 2>&1; RC=$?
kill "$LOCK_PID" 2>/dev/null; wait "$LOCK_PID" 2>/dev/null; LOCK_PID=""
check "sync refuses while another sync holds the lock (exit 1)" "$RC/$(grep -c 'already running' "$ROOT/S10lock.log")" 1/1
newnode F; omi F peer add "$(url D)" >/dev/null; omi F sync >/dev/null 2>&1
check "F = D after sync" "$(same D F)" yes
omi D export --gzip --out "$ROOT/snapD" >/dev/null 2>&1; omi F export --gzip --out "$ROOT/snapF" >/dev/null 2>&1
check "same events give byte-identical gzip snapshots" "$(cat "$ROOT"/snapD/*.jsonl.gz | sha)" "$(cat "$ROOT"/snapF/*.jsonl.gz | sha)"
omi F stop >/dev/null
sed -i.bak -e "s/^port = .*/port = $(port D)/" "$ROOT/homes/F/omi.conf"
omi F start > "$ROOT/S10port.log" 2>&1; RC=$?
check "start on a port already in use exits 1" "$RC/$(grep -c 'already in use' "$ROOT/S10port.log")" 1/1
check "...and the relay on that port is untouched" "$(has D "$DN")" yes

section "W search web interface from the installed package (omi serve)"
WEBPORT=$((BASE_PORT+8))
omi D serve --port "$WEBPORT" > "$ROOT/W-serve.log" 2>&1 & SERVE_PID=$!
web() { python3 -c 'import sys,urllib.request
try: print(urllib.request.urlopen("http://127.0.0.1:%s%s" % (sys.argv[1], sys.argv[2]), timeout=5).read().decode("utf-8","replace"))
except Exception as e: print("ERROR", e)' "$WEBPORT" "$1"; }
for _ in $(seq 1 100); do web / | grep -q '^ERROR' || break; sleep 0.2; done
check "omi serve answers on loopback" "$(web / | grep -c '^ERROR')" 0
check "/search finds a published listing by title" "$(web '/search?q=d-new-listing' | grep -c 'd-new-listing' | awk '{print ($1>0)?"yes":"no"}')" yes
check "/api/search returns that listing's event id" "$(web '/api/search?q=d-new-listing' | grep -c "$DN" | awk '{print ($1>0)?"yes":"no"}')" yes
kill "$SERVE_PID" 2>/dev/null; wait "$SERVE_PID" 2>/dev/null; SERVE_PID=""

echo "== RESULT pass=$PASS fail=$FAIL"
[ "$FAIL" -eq 0 ] || { printf '  failed: %s\n' "${FAILED[@]}"; exit 1; }
