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
}

resolve_ref() {  # prints the full commit hash of a tag, branch or commit
  git --git-dir="$OMI_ROOT/repo.git" rev-parse --verify --quiet "$1^{commit}" \
    || fail "ref '$1' not found in $OMI_REPO_URL (use a tag or a full commit hash)"
}

# install_release REF [STRFRY_BINARY] [NAK_BINARY]
# Builds REF into $OMI_ROOT/releases/<first 12 hex of commit> with node/install.sh, as the
# omi user. Reuses strfry and nak from the current release when the pins are unchanged,
# so an upgrade that does not change node/VERSIONS takes seconds instead of a rebuild.
# Sets RELEASE_DIR. Idempotent: a completed release is never rebuilt.
install_release() {
  ref="$1"; strfry_bin="${2:-}"; nak_bin="${3:-}"
  sha="$(resolve_ref "$ref")"
  rel="$(printf '%.12s' "$sha")"
  RELEASE_DIR="$OMI_ROOT/releases/$rel"
  if [ -f "$RELEASE_DIR/.complete" ]; then
    say "release $rel ($ref) already installed"
    return 0
  fi
  build="$OMI_ROOT/build/$rel"
  # Safety when running as root: $OMI_ROOT/build is writable by the omi user, so root never
  # reads, writes or executes anything there. The source tree is extracted and built as omi;
  # root takes the pins and deploy/ straight from the root-owned git mirror, and takes
  # ownership of the release (without following links) before writing into it.
  rm -rf "$RELEASE_DIR"
  as_omi rm -rf "$build"
  as_omi mkdir -p "$build"
  mkdir -p "$RELEASE_DIR"
  git --git-dir="$OMI_ROOT/repo.git" archive "$sha" | as_omi tar -x -C "$build"
  git --git-dir="$OMI_ROOT/repo.git" cat-file -e "$sha:node/install.sh" 2>/dev/null || fail "commit $sha has no node/install.sh"
  pins="$(git --git-dir="$OMI_ROOT/repo.git" show "$sha:node/VERSIONS" | sh -c '. /dev/stdin; printf "%s %s" "$STRFRY_COMMIT" "$NAK_VERSION"')"
  want_strfry="$(printf '%.7s' "${pins% *}")"
  want_nak="${pins#* }"
  cur="$OMI_ROOT/current/bin"
  if [ -z "$strfry_bin" ] && [ -x "$cur/strfry" ] && "$cur/strfry" --version 2>/dev/null | grep -q "g$want_strfry"; then
    strfry_bin="$cur/strfry"
    say "reusing strfry $want_strfry from the current release"
  fi
  if [ -z "$nak_bin" ] && [ -x "$cur/nak" ] && "$cur/nak" --version </dev/null 2>/dev/null | grep -q "$want_nak"; then
    nak_bin="$cur/nak"
  fi
  if is_root; then chown -h "$OMI_USER:$OMI_USER" "$RELEASE_DIR"; fi
  set -- --prefix "$RELEASE_DIR"
  [ -n "$strfry_bin" ] && set -- "$@" --strfry-binary "$strfry_bin"
  [ -n "$nak_bin" ] && set -- "$@" --nak-binary "$nak_bin"
  [ -z "$strfry_bin" ] && say "building strfry $want_strfry (5 to 15 minutes on a small server)"
  as_omi sh "$build/node/install.sh" "$@" || fail "node/install.sh failed for $rel"
  if is_root; then
    chown -hR root:root "$RELEASE_DIR"
    chmod -R go-w "$RELEASE_DIR"
  fi
  rm -rf "$RELEASE_DIR/deploy" "$RELEASE_DIR/RELEASE"
  if git --git-dir="$OMI_ROOT/repo.git" cat-file -e "$sha:deploy" 2>/dev/null; then
    git --git-dir="$OMI_ROOT/repo.git" archive "$sha" deploy | tar -x -C "$RELEASE_DIR"
  else
    warn "commit $rel has no deploy/ directory"
  fi
  printf 'ref=%s\ncommit=%s\ninstalled=%s\n' "$ref" "$sha" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$RELEASE_DIR/RELEASE"
  touch "$RELEASE_DIR/.complete"
  as_omi rm -rf "$build"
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
  for f in "$OMI_ROOT"/current/deploy/systemd/*.service "$OMI_ROOT"/current/deploy/systemd/*.timer; do
    [ -f "$f" ] || continue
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
