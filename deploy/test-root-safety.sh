#!/bin/sh
# Root-safety test for bootstrap.sh and lib.sh on a Linux host already set up by
# bootstrap.sh (run as root; used by CI). The omi user owns /var/lib/omi and /opt/omi/build,
# so it can plant symbolic links there. This test plants links pointing at root-owned
# canaries in /etc and reruns the root code paths; the canaries must stay untouched and
# nothing under /var/lib/omi may end up owned by root.
#
#   sudo sh deploy/test-root-safety.sh --domain omi-ci.localhost --ref <commit> --repo <path> [bootstrap args...]
set -u
[ "$(id -u)" = 0 ] || { echo "run as root"; exit 1; }
HERE="$(cd "$(dirname "$0")" && pwd)"
OMI_HOME=/var/lib/omi/node; BK=/var/lib/omi/backups
FAILS=0
ok() { echo "PASS  $*"; }
bad() { echo "FAIL  $*"; FAILS=$((FAILS + 1)); }
as_omi() { (cd / && runuser -u omi -- "$@"); }

rm -rf /etc/omi-canary-dir /etc/omi-canary-build /etc/omi-canary-webconf
install -d -m 0700 -o root -g root /etc/omi-canary-dir /etc/omi-canary-build

# 1. web.conf replaced by a link to a root-only location
rm -f "$OMI_HOME/web.conf"
as_omi ln -s /etc/omi-canary-webconf "$OMI_HOME/web.conf"
sh "$HERE/bootstrap.sh" "$@" --no-firewall > /tmp/omi-rs-1.log 2>&1
[ ! -e /etc/omi-canary-webconf ] && ok "web.conf link not followed by root" || bad "root wrote through the web.conf link"
grep -q "web.conf is a symbolic link" /tmp/omi-rs-1.log && ok "bootstrap warned about the web.conf link" || bad "no warning about the web.conf link"
as_omi rm -f "$OMI_HOME/web.conf"

# 2. backups directory replaced by a link to a root-owned directory
as_omi mv "$BK" "$BK.real"
as_omi ln -s /etc/omi-canary-dir "$BK"
sh "$HERE/bootstrap.sh" "$@" --no-firewall > /tmp/omi-rs-2.log 2>&1; rc=$?
[ "$(stat -c %U:%a /etc/omi-canary-dir)" = "root:700" ] && ok "backup-dir link did not change the canary's owner or mode" || bad "canary dir changed: $(stat -c %U:%a /etc/omi-canary-dir)"
[ "$rc" != 0 ] && grep -q "symbolic link" /tmp/omi-rs-2.log && ok "bootstrap refused the backup-dir link" || bad "bootstrap did not refuse the backup-dir link (exit $rc)"
as_omi rm -f "$BK"; as_omi mv "$BK.real" "$BK"

# 3. build directory of a release about to be installed replaced by a link
( OMI_REPO_URL="${OMI_REPO_URL:-}"; PROG=rs; . "$HERE/lib.sh"
  sha="$(resolve_ref 5c3141a)"; rel="$(printf '%.12s' "$sha")"
  rm -rf "$OMI_ROOT/releases/$rel"
  as_omi ln -sfn /etc/omi-canary-build "$OMI_ROOT/build/$rel"
  install_release 5c3141a "$OMI_ROOT/current/bin/strfry" "$OMI_ROOT/current/bin/nak" > /tmp/omi-rs-3.log 2>&1 )
[ "$(stat -c %U:%a /etc/omi-canary-build)" = "root:700" ] && [ -z "$(ls -A /etc/omi-canary-build)" ] \
  && ok "build-dir link did not touch the canary" || bad "canary build dir touched: $(stat -c %U:%a /etc/omi-canary-build) $(ls -A /etc/omi-canary-build)"
r="$(find /opt/omi/releases -maxdepth 1 -name '5c3141a*' | head -n 1)"
[ -n "$r" ] && [ "$(stat -c %U "$r")" = root ] && [ -z "$(find "$r" ! -user root | head -n 1)" ] \
  && ok "installed release is entirely root-owned" || bad "release $r not entirely root-owned"

# 4. nothing root-owned inside the omi data tree
left="$(find /var/lib/omi ! -user omi | head -n 5)"
[ -z "$left" ] && ok "no root-owned files under /var/lib/omi" || bad "root-owned files under /var/lib/omi: $left"

rm -rf /etc/omi-canary-dir /etc/omi-canary-build /etc/omi-canary-webconf
echo "failures: $FAILS"
[ "$FAILS" = 0 ]
