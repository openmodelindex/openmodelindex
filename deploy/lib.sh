# Shared functions for deploy/bootstrap.sh and deploy/upgrade.sh. POSIX sh; sourced, not run.
#
# Layout on a server (all overridable through the environment, which the local topology
# test uses to run the same code without root or systemd):
#   OMI_ROOT  /opt/omi            releases/<commit12>/  one install.sh prefix per release
#                                 current -> releases/<commit12>   what the services run
#                                 previous -> releases/<commit12>  target of --rollback
#                                 repo.git                         bare mirror of the repository
#                                 build/                           temporary source trees
#   OMI_DATA  /var/lib/omi        node/     the node home (omi.conf, db, keys, logs)
#                                 backups/  snapshots written by backup.sh
#   OMI_USER  omi                 unprivileged user that builds releases and runs services

OMI_ROOT="${OMI_ROOT:-/opt/omi}"
OMI_DATA="${OMI_DATA:-/var/lib/omi}"
OMI_USER="${OMI_USER:-omi}"
OMI_REPO_URL="${OMI_REPO_URL:-https://github.com/openmodelindex/openmodelindex.git}"
OMI_HOME="${OMI_HOME:-$OMI_DATA/node}"
OMI_BACKUP_DIR="${OMI_BACKUP_DIR:-$OMI_DATA/backups}"
PROG="${PROG:-omi-deploy}"

say() { printf '%s\n' "$PROG: $*"; }
warn() { printf '%s\n' "$PROG: WARNING: $*" >&2; }
fail() { printf '%s\n' "$PROG: ERROR: $*" >&2; exit 1; }
is_root() { [ "$(id -u)" = 0 ]; }

# Run a command as the omi user (as the current user when not root, for local tests).
as_omi() {
  if is_root; then
    (cd / && runuser -u "$OMI_USER" -- env HOME="$OMI_DATA" PATH=/usr/local/bin:/usr/bin:/bin "$@")
  else
    "$@"
  fi
}

omi_cur() { as_omi "$OMI_ROOT/current/bin/omi" --home "$OMI_HOME" "$@"; }

# Atomic replacement of a symlink (rename(2)); works on Linux and macOS.
set_link() {  # set_link TARGET LINKPATH
  ln -sfn "$1" "$2.new"
  python3 -c 'import os, sys; os.replace(sys.argv[1], sys.argv[2])' "$2.new" "$2"
}

link_target() { [ -L "$1" ] && python3 -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$1" || true; }

# safe.directory: a local --repo path is usually owned by another user than root.
update_mirror() {
  if [ ! -d "$OMI_ROOT/repo.git" ]; then
    say "cloning $OMI_REPO_URL"
    git -c safe.directory='*' clone --quiet --bare "$OMI_REPO_URL" "$OMI_ROOT/repo.git"
  else
    git -c safe.directory='*' --git-dir="$OMI_ROOT/repo.git" fetch --quiet --prune --tags "$OMI_REPO_URL" '+refs/heads/*:refs/heads/*'
  fi
  # The mirror decides what code root installs: root-owned and writable by root only, whatever
  # the umask or default ACLs of the host (CI runners showed drwxrwxrwx+).
  chown -R root:root "$OMI_ROOT/repo.git" 2>/dev/null || true
  setfacl -R -b "$OMI_ROOT/repo.git" 2>/dev/null || true
  chmod -R go-w "$OMI_ROOT/repo.git"
}

resolve_ref() {  # prints the full commit hash of a tag, branch or commit
  git --git-dir="$OMI_ROOT/repo.git" rev-parse --verify --quiet "$1^{commit}" \
    || fail "ref '$1' not found in $OMI_REPO_URL (use a tag or a full commit hash)"
}

# release_trusted DIR: the release and everything in it is owned by the installing user
# (root on a server), nothing is writable by group or others, there are no symbolic links
# or special files, and .complete exists. Anything else is rebuilt.
release_trusted() {
  [ -d "$1" ] && [ ! -L "$1" ] && [ -f "$1/.complete" ] || return 1
  python3 - "$1" "$(id -u)" <<'PY'
import os, stat, sys
top, uid = sys.argv[1], int(sys.argv[2])
for root, dirs, files in os.walk(top):
    for name in [""] + dirs + files:
        st = os.lstat(os.path.join(root, name) if name else root)
        if st.st_uid != uid or st.st_mode & 0o022 or not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
            sys.exit(1)
PY
}

# install_release REF [STRFRY_BINARY] [NAK_BINARY]
# Installs REF as $OMI_ROOT/releases/<first 12 hex of commit>. Sets RELEASE_DIR.
#
# Trust boundary (when run as root): the omi user builds, but never owns, an installed
# release. node/install.sh runs as omi into a staging prefix under $OMI_ROOT/build (omi
# owned). Root then copies the staged files through a tar stream into a new root-owned
# directory, rejects symbolic links and special files, sets modes 755/644, adds deploy/
# and the RELEASE file straight from the root-owned git mirror, writes .complete, and
# renames the directory into place. A partial release is removed on any failure. Root never
# executes, sources or writes into anything the omi user can modify.
# Reuses strfry and nak from the current release when the pins in node/VERSIONS are unchanged.
install_release() {
  ref="$1"; strfry_bin="${2:-}"; nak_bin="${3:-}"
  sha="$(resolve_ref "$ref")"
  rel="$(printf '%.12s' "$sha")"
  RELEASE_DIR="$OMI_ROOT/releases/$rel"
  if release_trusted "$RELEASE_DIR"; then
    say "release $rel ($ref) already installed"
    return 0
  fi
  if [ -e "$RELEASE_DIR" ] || [ -L "$RELEASE_DIR" ]; then
    warn "release $rel is incomplete or has unexpected ownership or modes; reinstalling"
    rm -rf "$RELEASE_DIR"
  fi
  build="$OMI_ROOT/build/$rel"
  partial="$OMI_ROOT/releases/.partial-$rel"
  rm -rf "$partial"
  trap 'rm -rf "$partial"' EXIT
  as_omi rm -rf "$build"
  as_omi mkdir -p "$build/src" "$build/prefix"
  git --git-dir="$OMI_ROOT/repo.git" archive "$sha" | as_omi tar -x -C "$build/src"
  git --git-dir="$OMI_ROOT/repo.git" cat-file -e "$sha:node/install.sh" 2>/dev/null || fail "commit $sha has no node/install.sh"
  pins="$(git --git-dir="$OMI_ROOT/repo.git" show "$sha:node/VERSIONS" | sh -c '. /dev/stdin; printf "%s %s" "$STRFRY_COMMIT" "$NAK_VERSION"')"
  want_strfry="$(printf '%.7s' "${pins% *}")"
  want_nak="${pins#* }"
  cur="$OMI_ROOT/current/bin"
  if [ -z "$strfry_bin" ] && [ -x "$cur/strfry" ] && as_omi "$cur/strfry" --version 2>/dev/null | grep -q "g$want_strfry"; then
    strfry_bin="$cur/strfry"
    say "reusing strfry $want_strfry from the current release"
  fi
  if [ -z "$nak_bin" ] && [ -x "$cur/nak" ] && as_omi "$cur/nak" --version </dev/null 2>/dev/null | grep -q "$want_nak"; then
    nak_bin="$cur/nak"
  fi
  set -- --prefix "$build/prefix"
  [ -n "$strfry_bin" ] && set -- "$@" --strfry-binary "$strfry_bin"
  [ -n "$nak_bin" ] && set -- "$@" --nak-binary "$nak_bin"
  [ -z "$strfry_bin" ] && say "building strfry $want_strfry (5 to 15 minutes on a small server)"
  as_omi sh "$build/src/node/install.sh" "$@" || fail "node/install.sh failed for $rel"

  mkdir -m 0700 "$partial"
  # The omi user writes the stream; root extracts it without taking owners from it.
  # Only bin/, lib/ and share/ are taken from the omi-built tree; nothing else it contains
  # (deploy/, RELEASE, .complete, src/) can reach the release. src/ (the strfry build tree)
  # is not kept; its source is the pinned upstream commit in share/omi/VERSIONS. Root never
  # executes anything from these directories: node tools always run as omi.
  for d in bin lib share; do
    [ -d "$build/prefix/$d" ] && [ ! -L "$build/prefix/$d" ] || fail "staged release has no $d/ directory"
  done
  as_omi tar -C "$build/prefix" -cf - bin lib share | tar -x -o -C "$partial" -f - || fail "could not copy the staged release"
  rm -rf "$partial/deploy" "$partial/RELEASE" "$partial/.complete" "$partial/src"
  bad="$(find "$partial" ! -type f ! -type d | head -n 3)"
  [ -z "$bad" ] || fail "staged release contains links or special files, refusing: $bad"
  if is_root; then chown -R root:root "$partial"; fi
  chmod -R u=rwX,go=rX "$partial"
  if git --git-dir="$OMI_ROOT/repo.git" cat-file -e "$sha:deploy" 2>/dev/null; then
    git --git-dir="$OMI_ROOT/repo.git" archive "$sha" deploy | tar -x -C "$partial" -f - -o
  else
    warn "commit $rel has no deploy/ directory"
  fi
  printf 'ref=%s\ncommit=%s\ninstalled=%s\n' "$ref" "$sha" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$partial/RELEASE"
  touch "$partial/.complete"
  chmod -R u=rwX,go=rX "$partial"
  chmod 0755 "$partial"
  mv "$partial" "$RELEASE_DIR"
  trap - EXIT
  as_omi rm -rf "$build"
  release_trusted "$RELEASE_DIR" || fail "installed release $rel failed the ownership check"
  say "installed release $rel ($ref)"
}

# Point `current` at a release and remember the old one as `previous`.
switch_current() {  # switch_current RELEASE_DIR
  old="$(link_target "$OMI_ROOT/current")"
  if [ -n "$old" ] && [ "$old" != "$(cd "$1" && pwd -P)" ]; then
    set_link "$old" "$OMI_ROOT/previous"
  fi
  set_link "$1" "$OMI_ROOT/current"
  say "current -> $(basename "$1")"
}

install_units() {  # copy systemd units from the current release; reload if any changed
  changed=0
  # Only omi-* units, from deploy/ of the current release, which root extracted from the
  # git mirror (never from the omi-built tree).
  for f in "$OMI_ROOT"/current/deploy/systemd/omi-*.service "$OMI_ROOT"/current/deploy/systemd/omi-*.timer; do
    [ -f "$f" ] && [ ! -L "$f" ] || continue
    dst="/etc/systemd/system/$(basename "$f")"
    if ! cmp -s "$f" "$dst"; then
      install -m 0644 "$f" "$dst"
      changed=1
    fi
  done
  if [ "$changed" = 1 ]; then systemctl daemon-reload; say "systemd units updated"; fi
}

# NO_SYSTEMD=1 (local tests): manage the relay with omi start/stop instead of systemctl.
restart_node() {
  omi_cur config >/dev/null
  if [ "${NO_SYSTEMD:-0}" = 1 ]; then
    omi_cur stop >/dev/null 2>&1 || true
    omi_cur start
  else
    systemctl restart omi-relay
    systemctl restart omi-sync
    systemctl restart omi-web || true
  fi
}

wait_healthy() {  # relay answers NIP-11 within 30 s
  i=0
  while [ "$i" -lt 30 ]; do
    if omi_cur status --json 2>/dev/null | python3 -c 'import json, sys; d = json.load(sys.stdin); sys.exit(0 if d.get("running") and "nip11" in d else 1)'; then
      return 0
    fi
    i=$((i + 1)); sleep 1
  done
  return 1
}

prune_releases() {  # keep current, previous and the newest $1 others
  keep="${1:-3}"
  cur="$(link_target "$OMI_ROOT/current")"; prev="$(link_target "$OMI_ROOT/previous")"
  ls -1t "$OMI_ROOT/releases" 2>/dev/null | while IFS= read -r r; do
    d="$OMI_ROOT/releases/$r"
    [ "$(cd "$d" && pwd -P)" = "$cur" ] && continue
    [ "$(cd "$d" && pwd -P)" = "$prev" ] && continue
    if [ "$keep" -gt 0 ]; then keep=$((keep - 1)); continue; fi
    rm -rf "$d" && say "removed old release $r"
  done
}
