# Shared helpers for the OMI replication experiments. Source, do not execute.
# Requires: strfry and khatru-node on PATH (or STRFRY/KHATRU set), nak, jq, python3.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${OMI_WORK:-$HERE/work}"
STRFRY="${STRFRY:-strfry}"
KHATRU="${KHATRU:-khatru-node}"
LOG="$WORK/log"
mkdir -p "$WORK" "$LOG"
# nak reads an event from stdin whenever stdin is not a terminal; an inherited
# open pipe makes it wait forever. Scripts pipe into nak explicitly when needed.
exec </dev/null

port_of() { case "$1" in A) echo 7771;; B) echo 7772;; C) echo 7773;; D) echo 7774;; E) echo 7775;; F) echo 7776;; esac; }
url_of() { echo "ws://127.0.0.1:$(port_of "$1")"; }

# Write a strfry config for node $1. $2 = extra env for the plugin (optional).
strfry_conf() {
  local n="$1" dir="$WORK/$1"
  mkdir -p "$dir/db"
  cat > "$dir/plugin.sh" <<EOF
#!/bin/sh
export OMI_BLOCK_AUTHORS="${2:-}"
exec python3 -I "$HERE/omi-policy.py"
EOF
  chmod +x "$dir/plugin.sh"
  # Start from upstream defaults, then override what OMI needs.
  sed -e "s#^db = .*#db = \"$dir/db/\"#" \
      -e "s#^\( *\)port = 7777#\1port = $(port_of "$n")#" \
      -e "s#^\( *\)plugin = \"\"#\1plugin = \"$dir/plugin.sh\"#" \
      -e "s#^\( *\)rejectEventsOlderThanSeconds = .*#\1rejectEventsOlderThanSeconds = ${OLDEST:-3153600000}#" \
      -e "s#^\( *\)name = \"strfry default\"#\1name = \"omi-test-$n\"#" \
      "$STRFRY_CONF_TEMPLATE" > "$dir/strfry.conf"
}

start_strfry() {
  local n="$1"
  [ -f "$WORK/$n/strfry.conf" ] || strfry_conf "$n" "${2:-}"
  "$STRFRY" --config="$WORK/$n/strfry.conf" relay > "$LOG/$n.relay.log" 2>&1 &
  echo $! > "$WORK/$n/pid"
  wait_port "$(port_of "$n")"
}

start_khatru() {
  local n="$1"; shift
  mkdir -p "$WORK/$n"
  "$KHATRU" -addr "127.0.0.1:$(port_of "$n")" -db "$WORK/$n/data" "$@" > "$LOG/$n.relay.log" 2>&1 &
  echo $! > "$WORK/$n/pid"
  wait_port "$(port_of "$n")"
}

stop_node() { local p; p="$(cat "$WORK/$1/pid" 2>/dev/null || true)"; [ -n "$p" ] && kill "$p" 2>/dev/null || true; sleep 0.5; }

wait_port() { for _ in $(seq 1 50); do nc -z 127.0.0.1 "$1" 2>/dev/null && return 0; sleep 0.2; done; echo "port $1 did not open" >&2; return 1; }

# Bidirectional NIP-77 sync, initiated by strfry node $1 against node $2's URL.
sync_both() { "$STRFRY" --config="$WORK/$1/strfry.conf" sync "$(url_of "$2")" --dir both >> "$LOG/sync.log" 2>&1; }

# Sorted list of event ids held by node $1.
# strfry nodes: read the local DB directly (strfry scan) as ground truth.
# other nodes: page through REQ results with until= so per-query limits cannot hide events.
ids_of() {
  local n="$1"
  if [ -f "$WORK/$n/strfry.conf" ]; then
    "$STRFRY" --config="$WORK/$n/strfry.conf" scan '{}' 2>/dev/null | jq -r .id | sort -u
  else
    local until="" page out="$WORK/$n/ids.tmp"; : > "$out"
    while :; do
      page="$(nak req -k 2003 -k 7864 -k 1985 -l 200 ${until:+--until $until} "$(url_of "$n")" 2>/dev/null || true)"
      [ -z "$page" ] && break
      local before; before="$(sort -u "$out" | wc -l)"
      echo "$page" | jq -r .id >> "$out"
      [ "$(sort -u "$out" | wc -l)" -eq "$before" ] && break
      until="$(echo "$page" | jq -s 'map(.created_at)|min')"
    done
    sort -u "$out"
  fi
}

digest_of() { ids_of "$1" | shasum -a 256 | cut -c1-16; }
count_of() { ids_of "$1" | wc -l | tr -d ' '; }

report() { printf '%-4s count=%-5s idset=%s\n' "$1" "$(count_of "$1")" "$(digest_of "$1")"; }

# Publish a synthetic listing signed by key $1 to node $2. Extra args forwarded to nak.
publish_listing() {
  local sec="$1" node="$2" name="$3"; shift 3
  local x btmh rev
  x="$(head -c 20 /dev/urandom | xxd -p)"
  btmh="1220$(head -c 32 /dev/urandom | xxd -p -c 64)"
  rev="$(head -c 20 /dev/urandom | xxd -p)"
  nak event --sec "$sec" -k 2003 -c "Synthetic test model $name. Not a real model." \
    -t title="$name" -t x="$x" -t btmh="$btmh" -t t=omi-v0 -t t=ai-model \
    -t i="tcat:ai,model" -t file="model.safetensors;1048576" -t file="config.json;512" \
    -t license=Apache-2.0 -t publisher="Synthetic Lab" -t revision="$rev" \
    -t r="https://example.invalid/synthetic/$name" -t format=safetensors -t size=1049088 \
    "$@" "$(url_of "$node")" 2>>"$LOG/publish.log" | jq -r .id
}
