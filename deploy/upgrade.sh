#!/bin/sh
# Upgrade, roll back or list the OMI software releases on a node set up by bootstrap.sh.
# Node data (/var/lib/omi) is never modified except through `omi config`; a snapshot is
# taken before every switch.
#
#   sudo upgrade.sh --ref v0.2.1           install that tag (or commit), switch, restart, verify
#   sudo upgrade.sh --rollback             switch back to the previous release
#   upgrade.sh --list                      show installed releases
#
# Options:
#   --repo URL            repository to fetch from (default the public OMI repository)
#   --keep N              old releases to keep besides current and previous (default 2)
#   --strfry-binary PATH  use this strfry (must be the commit pinned in node/VERSIONS)
#   --nak-binary PATH     use this nak (must be the version pinned in node/VERSIONS)
#   --no-snapshot         skip the snapshot before switching
#   --no-systemd          manage the relay with omi start/stop (local tests only)
#
# If the new release's relay does not answer within 30 seconds, the previous release is
# restored automatically. If node/VERSIONS changes the strfry commit, read the release
# notes first: an older strfry may not open a database written by a newer one, in which
# case rollback means restoring the pre-upgrade snapshot (see DEPLOYMENT.md).
set -eu

PROG=upgrade
HERE="$(cd "$(dirname "$0")" && pwd)"
# The system settings apply to the systemd install only. With --no-systemd (local and test
# installs) the caller's OMI_ROOT/OMI_DATA must not be overridden by a system install on the
# same host (seen in CI, where bootstrap.sh and the topology test share one runner).
case " $* " in
  *" --no-systemd "*) ;;
  *) if [ -r /etc/default/omi ]; then . /etc/default/omi; fi ;;
esac
. "$HERE/lib.sh"

MODE=""; REF=""; KEEP=2; STRFRY=""; NAK=""; SNAPSHOT=1
while [ $# -gt 0 ]; do
  case "$1" in
    --ref) MODE=upgrade; REF="$2"; shift 2 ;;
    --rollback) MODE=rollback; shift ;;
    --list) MODE=list; shift ;;
    --repo) OMI_REPO_URL="$2"; shift 2 ;;
    --keep) KEEP="$2"; shift 2 ;;
    --strfry-binary) STRFRY="$2"; shift 2 ;;
    --nak-binary) NAK="$2"; shift 2 ;;
    --no-snapshot) SNAPSHOT=0; shift ;;
    --no-systemd) NO_SYSTEMD=1; shift ;;
    -h|--help) sed -n '2,23p' "$0"; exit 0 ;;
    *) fail "unknown option $1" ;;
  esac
done

if [ "$MODE" = list ]; then
  cur="$(link_target "$OMI_ROOT/current")"; prev="$(link_target "$OMI_ROOT/previous")"
  for d in "$OMI_ROOT"/releases/*; do
    [ -d "$d" ] || continue
    mark="  "
    [ "$(cd "$d" && pwd -P)" = "$cur" ] && mark="* "
    [ "$(cd "$d" && pwd -P)" = "$prev" ] && mark="p "
    info="$(tr '\n' ' ' < "$d/RELEASE" 2>/dev/null || echo incomplete)"
    printf '%s%s  %s\n' "$mark" "$(basename "$d")" "$info"
  done
  echo "(* current, p previous)"
  exit 0
fi

[ -n "$MODE" ] || fail "give --ref REF, --rollback or --list (see --help)"
if [ "${NO_SYSTEMD:-0}" != 1 ]; then is_root || fail "run as root (sudo)"; fi
[ -L "$OMI_ROOT/current" ] || fail "$OMI_ROOT/current does not exist; run bootstrap.sh first"
[ -f "$OMI_HOME/omi.conf" ] || fail "no node at $OMI_HOME"

snapshot() {
  [ "$SNAPSHOT" = 1 ] || return 0
  say "snapshot before switching"
  as_omi "$OMI_ROOT/current/bin/omi" --home "$OMI_HOME" export --gzip --out "$OMI_BACKUP_DIR" | sed 's/^/  /'
}

activate() {  # activate RELEASE_DIR; returns non-zero if the relay does not come up
  switch_current "$1"
  if [ "${NO_SYSTEMD:-0}" != 1 ]; then install_units; fi
  restart_node
  wait_healthy
}

FROM="$(link_target "$OMI_ROOT/current")"

if [ "$MODE" = rollback ]; then
  TO="$(link_target "$OMI_ROOT/previous")"
  [ -n "$TO" ] || fail "no previous release to roll back to"
  release_trusted "$TO" || fail "previous release $TO is incomplete or not root-owned and read-only; reinstall it with --ref"
  snapshot
  activate "$TO" || fail "relay did not come up after rollback; see journalctl -u omi-relay"
  set_link "$FROM" "$OMI_ROOT/previous"
  say "rolled back from $(basename "$FROM") to $(basename "$TO")"
  exit 0
fi

update_mirror
install_release "$REF" "$STRFRY" "$NAK"
TO="$(cd "$RELEASE_DIR" && pwd -P)"
if [ "$TO" = "$FROM" ]; then
  say "release $(basename "$TO") is already current; nothing to do"
  exit 0
fi
snapshot
if activate "$TO"; then
  say "upgraded $(basename "$FROM") -> $(basename "$TO")"
  prune_releases "$KEEP"
else
  warn "relay did not come up on $(basename "$TO"); rolling back to $(basename "$FROM")"
  activate "$FROM" || fail "rollback also failed; see journalctl -u omi-relay and DEPLOYMENT.md (restore)"
  set_link "$TO" "$OMI_ROOT/previous"
  fail "upgrade to $REF failed and was rolled back"
fi
