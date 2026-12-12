#!/usr/bin/env bash
# systemd test for the shipped user units (node/systemd/omi-relay.service, omi-sync.service).
#
# Uses the documented default layout: package installed in ~/.local/omi, node home ~/.omi.
# Because it creates ~/.omi and user units, it refuses to run unless OMI_SYSTEMD_TEST=1
# (CI sets it). Needs a working `systemctl --user` (lingering user manager).
#
#   OMI_SYSTEMD_TEST=1 BASE_PORT=17860 bash node/tests/ci/systemd-test.sh
#
# Checks: units start; relay answers; sync unit pulls a peer's listing; relay restarts after
# SIGKILL with data intact; sync unit restarts after SIGKILL; data survives a service restart
# and a full stop/start; a stale relay.pid naming another live process (as after a reboot).
set -uo pipefail
exec </dev/null
[ "${OMI_SYSTEMD_TEST:-0}" = 1 ] || { echo "refusing: set OMI_SYSTEMD_TEST=1 (this writes ~/.omi and ~/.config/systemd/user)"; exit 1; }

PREFIX="$HOME/.local/omi"
HOMEDIR="$HOME/.omi"
PEERDIR="$HOME/.omi-ci-peer"
BASE_PORT="${BASE_PORT:-17860}"
P_MAIN=$((BASE_PORT+1)); P_PEER=$((BASE_PORT+2))
UNITDIR="$HOME/.config/systemd/user"
NODE="$(cd "$(dirname "$0")/../.." && pwd)"
PASS=0; FAIL=0; XFAIL=0; FAILED=()
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"

check() { if [ "$2" = "$3" ]; then PASS=$((PASS+1)); echo "  PASS $1"; else FAIL=$((FAIL+1)); FAILED+=("$1"); echo "  FAIL $1 (got '$2', want '$3')"; fi; }
# Known issue tracked in sprint requests: reported, does not fail the run; says so once fixed.
known() { if [ "$2" = "$3" ]; then PASS=$((PASS+1)); echo "  PASS $1 (known issue is fixed)"; else XFAIL=$((XFAIL+1)); echo "  KNOWN-ISSUE $1 (got '$2', want '$3')"; fi; }
sc() { systemctl --user "$@"; }
mainpid() { sc show -p MainPID --value "$1"; }
nrestarts() { sc show -p NRestarts --value "$1"; }
omi() { "$PREFIX/bin/omi" "$@"; }
ids() { "$PREFIX/bin/strfry" --config="$1/strfry.conf" scan '{}' 2>/dev/null | python3 -c 'import sys,json
for l in sys.stdin:
    l=l.strip()
    if l.startswith("{"): print(json.loads(l)["id"])' | sort -u; }
has() { ids "$1" | grep -qx "$2" && echo yes || echo no; }
answers() { python3 - "$1" <<'EOF'
import json, sys, urllib.request
r = urllib.request.Request("http://127.0.0.1:%s" % sys.argv[1], headers={"Accept": "application/nostr+json"})
try:
    json.load(urllib.request.urlopen(r, timeout=2)); print("yes")
except Exception:
    print("no")
EOF
}
# wait_for SECONDS CMD... : poll until CMD prints "yes"
wait_for() { local t="$1"; shift; local i; for ((i=0; i<t*2; i++)); do [ "$("$@")" = yes ] && { echo yes; return; }; sleep 0.5; done; echo no; }
pid_changed() { local p; p="$(mainpid "$1")"; [ "$p" != 0 ] && [ "$p" != "$2" ] && [ "$(sc is-active "$1")" = active ] && echo yes || echo no; }
pub() { python3 "$NODE/tests/make_template.py" listing "$2" | omi --home "$1" publish - 2>&1 | sed -n 's/^published \([0-9a-f]*\).*/\1/p'; }
cleanup() {
  sc disable --now omi-sync.service omi-relay.service >/dev/null 2>&1
  omi --home "$PEERDIR" stop >/dev/null 2>&1
  [ -n "${SLEEPER:-}" ] && kill "$SLEEPER" 2>/dev/null
  rm -f "$UNITDIR/omi-relay.service" "$UNITDIR/omi-sync.service"; sc daemon-reload 2>/dev/null
  if [ "${KEEP:-0}" != 1 ]; then rm -rf "$HOMEDIR" "$PEERDIR"; fi
}
trap cleanup EXIT

echo "== setup"
[ -x "$PREFIX/bin/omi" ] || { echo "no installed package in $PREFIX"; exit 1; }
sc is-system-running >/dev/null 2>&1; echo "  user manager state: $(sc is-system-running 2>&1)"
[ -e "$HOMEDIR" ] && { echo "$HOMEDIR already exists; refusing to touch it"; exit 1; }
omi --home "$HOMEDIR" init --port "$P_MAIN" --name ci-systemd >/dev/null || exit 1
omi --home "$HOMEDIR" key new >/dev/null || exit 1
sed -i.bak -e 's/^interval = .*/interval = 3/' -e 's/^jitter = .*/jitter = 1/' "$HOMEDIR/omi.conf"
omi --home "$PEERDIR" init --port "$P_PEER" --name ci-peer >/dev/null && omi --home "$PEERDIR" start >/dev/null || exit 1
omi --home "$PEERDIR" key new >/dev/null
omi --home "$HOMEDIR" peer add "ws://127.0.0.1:$P_PEER" >/dev/null || exit 1
mkdir -p "$UNITDIR"
cp "$PREFIX/share/omi/systemd/omi-relay.service" "$PREFIX/share/omi/systemd/omi-sync.service" "$UNITDIR/"
sc daemon-reload
sc enable --now omi-relay.service omi-sync.service
sleep 1

echo "== units start"
check "relay unit active" "$(sc is-active omi-relay.service)" active
check "relay answers NIP-11" "$(wait_for 20 answers "$P_MAIN")" yes
check "sync unit active" "$(sc is-active omi-sync.service)" active
RPID="$(mainpid omi-relay.service)"
check "relay MainPID is strfry (exec, no wrapper)" "$(basename "$(readlink "/proc/$RPID/exe" 2>/dev/null)")" strfry
check "omi status sees the systemd relay" "$(omi --home "$HOMEDIR" status 2>&1 | grep -c "(pid $RPID)" | awk '{print ($1>0)?"yes":"no"}')" yes

echo "== sync unit pulls from the peer"
FROM_PEER="$(pub "$PEERDIR" ci-from-peer)"
check "peer listing arrives through omi-sync.service" "$(wait_for 60 has "$HOMEDIR" "$FROM_PEER")" yes
LOCAL="$(pub "$HOMEDIR" ci-local-before-kill)"
check "local listing published" "$(has "$HOMEDIR" "$LOCAL")" yes

echo "== relay restarts after SIGKILL"
R0="$(nrestarts omi-relay.service)"
kill -9 "$RPID"
check "relay restarted with a new pid (RestartSec=10)" "$(wait_for 40 pid_changed omi-relay.service "$RPID")" yes
check "NRestarts increased" "$(( $(nrestarts omi-relay.service) > R0 ))" 1
check "relay answers after restart" "$(wait_for 20 answers "$P_MAIN")" yes
check "data intact after SIGKILL" "$(has "$HOMEDIR" "$LOCAL")$(has "$HOMEDIR" "$FROM_PEER")" yesyes
check "sync unit still active" "$(sc is-active omi-sync.service)" active

echo "== sync unit restarts after SIGKILL"
SPID="$(mainpid omi-sync.service)"
kill -9 "$SPID"
check "sync restarted with a new pid (RestartSec=30)" "$(wait_for 60 pid_changed omi-sync.service "$SPID")" yes
FROM_PEER2="$(pub "$PEERDIR" ci-from-peer-after-sync-restart)"
check "restarted sync unit keeps syncing" "$(wait_for 60 has "$HOMEDIR" "$FROM_PEER2")" yes

echo "== persistence across service restart and full stop/start"
sc restart omi-relay.service
check "relay answers after systemctl restart" "$(wait_for 20 answers "$P_MAIN")" yes
check "data intact after restart" "$(has "$HOMEDIR" "$LOCAL")" yes
check "sync unit active after relay restart (Requires=)" "$(wait_for 20 bash -c '[ "$(systemctl --user is-active omi-sync.service)" = active ] && echo yes')" yes
sc stop omi-sync.service omi-relay.service
check "relay port closed after stop" "$(answers "$P_MAIN")" no
sc start omi-relay.service omi-sync.service
check "relay answers after stop/start" "$(wait_for 20 answers "$P_MAIN")" yes
check "data intact after stop/start" "$(has "$HOMEDIR" "$LOCAL")$(has "$HOMEDIR" "$FROM_PEER2")" yesyes

echo "== stale relay.pid naming an unrelated live process (pid reuse after reboot)"
sc stop omi-sync.service omi-relay.service
sleep 1000 & SLEEPER=$!
echo "$SLEEPER" > "$HOMEDIR/state/relay.pid"
sc start omi-relay.service
known "relay starts despite a stale pid file" "$(wait_for 20 answers "$P_MAIN")" yes
kill "$SLEEPER" 2>/dev/null; SLEEPER=""
sc restart omi-relay.service; sc start omi-sync.service

echo "== lingering"
check "linger enabled for $(id -un)" "$(loginctl show-user "$(id -un)" -p Linger --value 2>/dev/null)" yes

echo "== journal (last lines)"
journalctl --user -u omi-relay.service -u omi-sync.service --no-pager -n 15 2>/dev/null | sed 's/^/  /'
echo "== RESULT pass=$PASS fail=$FAIL known-issues=$XFAIL"
[ "$FAIL" -eq 0 ] || { printf '  failed: %s\n' "${FAILED[@]}"; exit 1; }
