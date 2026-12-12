#!/usr/bin/env bash
# Checks that hash identifiers carried as NIP-35-style "i" tag prefixes are
# indexed and queryable by unmodified relays (strfry and Khatru) with #i filters.
source "$(dirname "$0")/lib.sh"
set +e
rm -rf "$WORK"; mkdir -p "$WORK" "$LOG"
start_strfry A; start_khatru D -limit 500
K=$(nak key generate); SHA=$(head -c 32 /dev/urandom | xxd -p -c 64); V2="1220$(head -c 32 /dev/urandom | xxd -p -c 64)"
for n in A D; do
  publish_listing "$K" $n "itag-test" -t i="sha256:$SHA" -t i="btmh:$V2" -t i="ipfs:bafybeidmhdaoh23qj4qswhxvofzf4ecdoiwktyoiu6yx2nwzz52kstapua" >/dev/null
  publish_listing "$K" $n "unrelated" >/dev/null
  echo "$n #i sha256 hits: $(nak req -t i="sha256:$SHA" "$(url_of $n)" 2>/dev/null | wc -l | tr -d ' ')  #i btmh hits: $(nak req -t i="btmh:$V2" "$(url_of $n)" 2>/dev/null | wc -l | tr -d ' ')  total: $(count_of $n)"
done
stop_node A; stop_node D
