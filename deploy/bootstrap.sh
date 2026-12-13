#!/bin/sh
# Set up one public OMI node on a fresh Debian 12/13 or Ubuntu 24.04/26.04 server.
# Idempotent: run it again with the same arguments to repair or complete a setup; it never
# overwrites node data, keys or an existing omi.conf.
#
#   sudo sh deploy/bootstrap.sh --domain omi1.example.org --ref v0.2.6 \
#        [--name omi1] [--peer wss://omi2.example.org] [--peer wss://omi3.example.org]
#
# Required:
#   --domain NAME      public DNS name; its A/AAAA record must point at this server
#                      before Caddy can get a certificate (setup works before that)
#   --ref REF          git tag or full commit hash of the OMI repository to install
# Optional:
#   --name NAME        node name shown in NIP-11 (default: first label of --domain)
#   --peer URL         wss:// URL of another node; repeat for each peer
#   --email ADDR       contact address for the ACME account (certificate expiry notices)
#   --repo URL         repository (default https://github.com/openmodelindex/openmodelindex.git)
#   --relay-port N     strfry loopback port (default 7777)
#   --web-port N       search page loopback port (default 8090)
#   --ssh-port N       SSH port to keep open in the firewall (default: detected, else 22)
#   --proxy caddy|none use Caddy (default) or set up the proxy yourself (deploy/nginx/omi.conf)
#   --no-firewall      do not configure ufw
#   --tls-internal     Caddy's own CA instead of Let's Encrypt (tests without public DNS)
#   --strfry-binary P  use a strfry already built at the pinned commit (skips the build)
#   --nak-binary P     use a nak of the pinned version
#
# What it does, in order (each step is skipped when already done):
#   1. installs build and runtime packages with apt, enables unattended security upgrades
#   2. adds 2 GB of swap when the server has less than 3 GB of memory and no swap
#   3. creates the system user `omi` (no login shell, home /var/lib/omi)
#   4. installs the release into /opt/omi/releases/<commit> and points /opt/omi/current at it
#   5. writes /etc/default/omi, runs `omi init` once, adds the peers, writes web.conf,
#      limits journal retention to 14 days
#   6. installs and starts the systemd units (relay, sync, search page, daily backup)
#   7. installs Caddy from Caddy's official apt repository and writes /etc/caddy/Caddyfile
#   8. firewall: allow SSH, 80/tcp, 443/tcp, 443/udp; deny all other inbound traffic
#   9. runs deploy/healthcheck.sh
set -eu

PROG=bootstrap
HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/lib.sh"

DOMAIN=""; REF=""; NAME=""; PEERS=""; EMAIL=""; RELAY_PORT=7777; WEB_PORT=8090
SSH_PORT=""; PROXY=caddy; FIREWALL=1; TLS_INTERNAL=0; STRFRY=""; NAK=""
while [ $# -gt 0 ]; do
  case "$1" in
    --domain) DOMAIN="$2"; shift 2 ;;
    --ref) REF="$2"; shift 2 ;;
    --name) NAME="$2"; shift 2 ;;
    --peer) PEERS="$PEERS $2"; shift 2 ;;
    --email) EMAIL="$2"; shift 2 ;;
    --repo) OMI_REPO_URL="$2"; shift 2 ;;
    --relay-port) RELAY_PORT="$2"; shift 2 ;;
    --web-port) WEB_PORT="$2"; shift 2 ;;
    --ssh-port) SSH_PORT="$2"; shift 2 ;;
    --proxy) PROXY="$2"; shift 2 ;;
    --no-firewall) FIREWALL=0; shift ;;
    --tls-internal) TLS_INTERNAL=1; shift ;;
    --strfry-binary) STRFRY="$2"; shift 2 ;;
    --nak-binary) NAK="$2"; shift 2 ;;
    -h|--help) sed -n '2,36p' "$0"; exit 0 ;;
    *) fail "unknown option $1 (see --help)" ;;
  esac
done

is_root || fail "run as root (sudo sh deploy/bootstrap.sh ...)"
[ -n "$DOMAIN" ] || fail "--domain is required"
[ -n "$REF" ] || fail "--ref is required (a release tag or full commit hash)"
printf '%s' "$DOMAIN" | grep -Eq '^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$' || fail "invalid --domain"
[ -n "$NAME" ] || NAME="${DOMAIN%%.*}"
printf '%s' "$NAME" | grep -Eq '^[A-Za-z0-9._-]{1,64}$' || fail "invalid --name (letters, digits, . _ -)"
case "$PROXY" in caddy|none) ;; *) fail "--proxy must be caddy or none" ;; esac
for p in $PEERS; do case "$p" in wss://*) ;; *) fail "peer $p must be a wss:// URL" ;; esac; done

. /etc/os-release
case "$ID:$VERSION_ID" in
  debian:12|debian:13|ubuntu:24.04|ubuntu:26.04) say "system: $PRETTY_NAME" ;;
  *) warn "untested system $PRETTY_NAME; continuing (Debian 12/13 and Ubuntu 24.04/26.04 are supported)" ;;
esac
export DEBIAN_FRONTEND=noninteractive

# 1. packages ------------------------------------------------------------------------
say "installing packages"
apt-get update -q
apt-get install -y -q --no-install-recommends \
  git g++ make pkg-config libtool perl ca-certificates curl gnupg python3 \
  libssl-dev zlib1g-dev liblmdb-dev libflatbuffers-dev libsecp256k1-dev libzstd-dev \
  ufw unattended-upgrades apt-transport-https debian-keyring debian-archive-keyring >/dev/null
if [ ! -f /etc/apt/apt.conf.d/20auto-upgrades ] || ! grep -q 'Unattended-Upgrade "1"' /etc/apt/apt.conf.d/20auto-upgrades; then
  printf 'APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\n' > /etc/apt/apt.conf.d/20auto-upgrades
  say "enabled unattended security upgrades"
fi

# 2. swap (the strfry build needs about 1.5 GB per compiler process) -------------------
mem_kb="$(awk '/^MemTotal:/ {print $2}' /proc/meminfo)"
if [ "$mem_kb" -lt 3000000 ] && [ "$(awk 'NR > 1' /proc/swaps | wc -l)" -eq 0 ] && [ -z "$STRFRY" ]; then
  say "adding a 2 GB swap file for the strfry build (memory: $((mem_kb / 1024)) MB)"
  fallocate -l 2G /swapfile 2>/dev/null || dd if=/dev/zero of=/swapfile bs=1M count=2048 status=none
  chmod 600 /swapfile
  mkswap /swapfile >/dev/null
  swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

# 3. user and directories ---------------------------------------------------------------
if ! id "$OMI_USER" >/dev/null 2>&1; then
  useradd --system --home-dir "$OMI_DATA" --create-home --shell /usr/sbin/nologin "$OMI_USER"
  say "created user $OMI_USER"
fi
# Directories inside omi-owned trees are created as omi, never by root, so a link the omi
# user planted cannot redirect a root chown/chmod. Root-owned paths are checked for links.
for d in "$OMI_DATA" "$OMI_ROOT" "$OMI_ROOT/releases"; do
  [ -L "$d" ] && fail "$d is a symbolic link; refusing"
done
install -d -m 0750 -o "$OMI_USER" -g "$OMI_USER" "$OMI_DATA"
install -d -m 0755 -o root -g root "$OMI_ROOT" "$OMI_ROOT/releases"
[ -L "$OMI_ROOT/build" ] && fail "$OMI_ROOT/build is a symbolic link; refusing"
install -d -m 0755 -o "$OMI_USER" -g "$OMI_USER" "$OMI_ROOT/build"
as_omi sh -c 'umask 027; [ -L "$1" ] && { echo "$1 is a symbolic link; refusing" >&2; exit 1; }; mkdir -p "$1"' sh "$OMI_BACKUP_DIR" \
  || fail "cannot create $OMI_BACKUP_DIR"

# 4. release --------------------------------------------------------------------------
update_mirror
install_release "$REF" "$STRFRY" "$NAK"
if [ "$(link_target "$OMI_ROOT/current")" != "$(cd "$RELEASE_DIR" && pwd -P)" ]; then
  if [ -L "$OMI_ROOT/current" ]; then
    warn "$OMI_ROOT/current points at another release; use deploy/upgrade.sh to change releases"
  else
    switch_current "$RELEASE_DIR"
  fi
fi

# 5. node ------------------------------------------------------------------------------
if [ ! -f /etc/default/omi ]; then
  sed -e "s/@DOMAIN@/$DOMAIN/" -e "s/@RELAY_PORT@/$RELAY_PORT/" -e "s/@WEB_PORT@/$WEB_PORT/" \
    "$OMI_ROOT/current/deploy/systemd/omi.default" > /etc/default/omi
  chmod 0644 /etc/default/omi
  say "wrote /etc/default/omi"
fi
. /etc/default/omi
if [ ! -f "$OMI_HOME/omi.conf" ]; then
  omi_cur init --name "$NAME" --port "$RELAY_PORT"
fi
for p in $PEERS; do omi_cur peer add "$p"; done
# Search page settings: show this node's public relay address; no access log (request
# lines include search terms). Written once; edit freely afterwards.
# Written by the omi user (not root), refusing links, so it cannot be redirected.
if [ ! -e "$OMI_HOME/web.conf" ] && [ ! -L "$OMI_HOME/web.conf" ]; then
  printf '# Search page settings (omi-web). See node/web/README.md.\n[web]\nrelay_url = wss://%s\naccess_log = false\n' "$DOMAIN" |
    as_omi sh -c 'umask 027; set -C; cat > "$1"' sh "$OMI_HOME/web.conf" || fail "cannot write $OMI_HOME/web.conf"
elif [ -L "$OMI_HOME/web.conf" ]; then
  warn "$OMI_HOME/web.conf is a symbolic link; left alone"
fi
# Logs: under systemd the relay, sync and search page log to the journal (strfry's relay
# log there contains only 127.0.0.1 behind Caddy). Keep the journal for 14 days.
if [ ! -f /etc/systemd/journald.conf.d/omi-retention.conf ]; then
  mkdir -p /etc/systemd/journald.conf.d
  printf '# Written by OMI deploy/bootstrap.sh (OPERATOR-PROFILE.md: minimize logs).\n[Journal]\nMaxRetentionSec=14day\nSystemMaxUse=500M\n' \
    > /etc/systemd/journald.conf.d/omi-retention.conf
  systemctl restart systemd-journald || true
  say "journal retention set to 14 days"
fi

# 6. services ---------------------------------------------------------------------------
install_units
systemctl daemon-reload
systemctl enable --now omi-relay.service omi-sync.service omi-web.service omi-backup.timer >/dev/null
systemctl restart omi-relay.service omi-sync.service
wait_healthy || fail "relay did not start; see journalctl -u omi-relay"
say "relay running on 127.0.0.1:$RELAY_PORT"
# First snapshot now, so backups are healthy from day one.
ls "$OMI_BACKUP_DIR"/omi-snapshot-*.manifest.json >/dev/null 2>&1 || systemctl start omi-backup.service

# 7. Caddy --------------------------------------------------------------------------------
CADDY_KEY_FPR=65760C51EDEA2017CEA2CA15155B6D79CA56EA34
if [ "$PROXY" = caddy ]; then
  if ! command -v caddy >/dev/null; then
    say "installing Caddy from its official apt repository"
    tmpkey="$(mktemp)"
    curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key -o "$tmpkey"
    got="$(gpg --show-keys --with-colons "$tmpkey" 2>/dev/null | awk -F: '/^fpr:/ {print $10; exit}')"
    [ "$got" = "$CADDY_KEY_FPR" ] || fail "Caddy signing key fingerprint is $got, expected $CADDY_KEY_FPR"
    gpg --dearmor < "$tmpkey" > /usr/share/keyrings/caddy-stable-archive-keyring.gpg
    rm -f "$tmpkey"
    chmod 0644 /usr/share/keyrings/caddy-stable-archive-keyring.gpg
    echo "deb [signed-by=/usr/share/keyrings/caddy-stable-archive-keyring.gpg] https://dl.cloudsmith.io/public/caddy/stable/deb/debian any-version main" \
      > /etc/apt/sources.list.d/caddy-stable.list
    apt-get update -q
    # The package starts Caddy with its default config; if that start fails (port 80 busy for a
    # moment), the install still succeeded and Caddy is started below with the OMI config.
    apt-get install -y -q caddy >/dev/null || command -v caddy >/dev/null || fail "could not install Caddy"
  fi
  new="$(mktemp)"
  {
    echo "# Written by OMI deploy/bootstrap.sh for $DOMAIN. Template: $OMI_ROOT/current/deploy/Caddyfile"
    if [ -n "$EMAIL" ]; then printf '{\n\temail %s\n}\n\n' "$EMAIL"; fi
    sed -e "s/@DOMAIN@/$DOMAIN/" -e "s/@RELAY_PORT@/$RELAY_PORT/" -e "s/@WEB_PORT@/$WEB_PORT/" \
      "$OMI_ROOT/current/deploy/Caddyfile" |
      if [ "$TLS_INTERNAL" = 1 ]; then sed "s/^$DOMAIN {\$/$DOMAIN {\n\ttls internal/"; else cat; fi
  } > "$new"
  if ! cmp -s "$new" /etc/caddy/Caddyfile; then
    [ -f /etc/caddy/Caddyfile ] && [ ! -f /etc/caddy/Caddyfile.orig ] && cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.orig
    caddy validate --adapter caddyfile --config "$new" >/dev/null 2>&1 || { caddy validate --adapter caddyfile --config "$new"; fail "generated Caddyfile is invalid"; }
    install -m 0644 "$new" /etc/caddy/Caddyfile
    systemctl enable caddy >/dev/null 2>&1 || true
    systemctl reload-or-restart caddy
    say "Caddy configured for https://$DOMAIN"
  fi
  rm -f "$new"
  # Idempotent repair: a rerun starts Caddy even when its config did not change.
  if ! systemctl is-active --quiet caddy; then
    systemctl enable caddy >/dev/null 2>&1 || true
    systemctl restart caddy || fail "Caddy did not start; see: journalctl -u caddy"
    say "Caddy started"
  fi
else
  say "proxy: none; configure your own (example: $OMI_ROOT/current/deploy/nginx/omi.conf)"
fi

# 8. firewall --------------------------------------------------------------------------
if [ "$FIREWALL" = 1 ]; then
  if [ -z "$SSH_PORT" ]; then
    SSH_PORT="$(sshd -T 2>/dev/null | awk '$1 == "port" {print $2; exit}')"
    [ -n "$SSH_PORT" ] || SSH_PORT=22
  fi
  ufw default deny incoming >/dev/null
  ufw default allow outgoing >/dev/null
  ufw allow "$SSH_PORT/tcp" >/dev/null
  ufw allow 80/tcp >/dev/null
  ufw allow 443/tcp >/dev/null
  ufw allow 443/udp >/dev/null
  ufw --force enable >/dev/null
  say "firewall: inbound allowed only on $SSH_PORT/tcp (SSH), 80/tcp, 443/tcp, 443/udp"
fi

# 9. check ---------------------------------------------------------------------------------
say "health check (public checks fail until DNS points here and Caddy has a certificate):"
CACERT=""
[ "$TLS_INTERNAL" = 1 ] && CACERT=/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt
set +e
if [ -n "$CACERT" ]; then sleep 3; sh "$OMI_ROOT/current/deploy/healthcheck.sh" --cacert "$CACERT"
else sh "$OMI_ROOT/current/deploy/healthcheck.sh"; fi
rc=$?
set -e
echo
say "done. This node: https://$DOMAIN (search page) and wss://$DOMAIN (relay, NIP-11, peers)"
say "peers: $(omi_cur peer list | tr '\n' ' ')"
say "useful: sudo -u $OMI_USER $OMI_ROOT/current/bin/omi --home $OMI_HOME status"
exit "$rc"
