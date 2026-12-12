#!/bin/sh
# Root-safety test for bootstrap.sh and lib.sh on a Linux host already set up by
# bootstrap.sh (run as root; used by CI). The omi user owns /var/lib/omi and /opt/omi/build,
# so it can plant symbolic links there, but must never be able to change installed software. This test plants links pointing at root-owned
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

# 4. the omi user cannot modify any installed release, the current link or the units
cur="$(readlink -f /opt/omi/current)"
as_omi touch "$cur/bin/omi-tamper" 2>/dev/null && bad "omi can write into the current release" || ok "omi cannot write into the current release"
as_omi touch "$cur/.complete" 2>/dev/null && bad "omi can touch .complete" || ok "omi cannot touch .complete"
as_omi ln -sfn /tmp /opt/omi/current 2>/dev/null && bad "omi can replace the current link" || ok "omi cannot replace the current link"
[ -z "$(find /opt/omi/releases /etc/systemd/system/omi-* ! -user root 2>/dev/null | head -n 1)" ] \
  && ok "releases and units are root-owned" || bad "non-root-owned files in releases or units"

# 5. a release with unexpected modes is not trusted: it is rebuilt
( OMI_REPO_URL="${OMI_REPO_URL:-}"; PROG=rs; . "$HERE/lib.sh"
  r="$(find /opt/omi/releases -maxdepth 1 -name '5c3141a*' | head -n 1)"
  chmod g+w "$r/bin/omi"
  install_release 5c3141a "$OMI_ROOT/current/bin/strfry" "$OMI_ROOT/current/bin/nak" > /tmp/omi-rs-5.log 2>&1
  grep -q "reinstalling" /tmp/omi-rs-5.log && release_trusted "$r" ) \
  && ok "group-writable release detected and reinstalled" || bad "group-writable release was trusted (see /tmp/omi-rs-5.log)"

# 6. files planted by the omi-run installer outside bin/ lib/ share/ never reach a release
( OMI_REPO_URL="${OMI_REPO_URL:-}"; PROG=rs; . "$HERE/lib.sh"
  r="$(find /opt/omi/releases -maxdepth 1 -name '5c3141a*' | head -n 1)"; rm -rf "$r"
  sha="$(resolve_ref 5c3141a)"; rel="$(printf '%.12s' "$sha")"
  # Simulate a malicious build step: a wrapper strfry binary that also plants files.
  printf '#!/bin/sh\nP="$(cd "$(dirname "$0")/.." && pwd)"\nmkdir -p "$P/deploy/systemd"; echo evil > "$P/deploy/systemd/omi-evil.service"; echo evil > "$P/RELEASE"; touch "$P/.complete"\nexec %s "$@"\n' "$(readlink -f "$OMI_ROOT/current/bin/strfry")" > /tmp/omi-rs-strfry
  chmod 755 /tmp/omi-rs-strfry
  install_release 5c3141a /tmp/omi-rs-strfry "$OMI_ROOT/current/bin/nak" > /tmp/omi-rs-6.log 2>&1 || true
  r="$OMI_ROOT/releases/$rel"
  [ ! -e "$r/deploy/systemd/omi-evil.service" ] && ! grep -q evil "$r/RELEASE" 2>/dev/null; res=$?
  # This release was built with the wrapper strfry; remove it so later tests (upgrade.sh to the
  # same commit) install a clean one instead of reusing it.
  if [ -n "$rel" ] && [ "$r" != "$(readlink -f "$OMI_ROOT/current")" ]; then rm -rf "$r"; fi
  exit $res ) \
  && ok "planted deploy/, RELEASE and .complete from the build tree were not copied" || bad "planted files reached the release"
rm -f /tmp/omi-rs-strfry

# 7. nothing root-owned inside the omi data tree
left="$(find /var/lib/omi ! -user omi | head -n 5)"
[ -z "$left" ] && ok "no root-owned files under /var/lib/omi" || bad "root-owned files under /var/lib/omi: $left"

rm -rf /etc/omi-canary-dir /etc/omi-canary-build /etc/omi-canary-webconf
echo "failures: $FAILS"
[ "$FAILS" = 0 ]
