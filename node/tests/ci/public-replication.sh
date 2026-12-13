#!/usr/bin/env bash
# Test a released node from a separate Docker host, using pirAItebay as a read-only source.
# This creates only temporary, unexposed containers and does not publish any events.
set -euo pipefail
umask 077
release="${OMI_TEST_RELEASE:-v0.2.5}"
peer="${OMI_TEST_PEER:-wss://piraitebay.com}"
[[ "$release" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]
[[ "$peer" == wss://* ]]
tmp="$(mktemp -d)"
a="omi-replication-${RANDOM}-$$"
b="$a-offline"
cleanup() {
    docker rm -fv "$a" "$b" >/dev/null 2>&1 || true
    rm -rf "$tmp"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
base="https://github.com/openmodelindex/openmodelindex/releases/download/$release"
curl -fsSL --retry 2 "$base/docker-compose.yml" -o "$tmp/docker-compose.yml"
curl -fsSL --retry 2 "$base/SHA256SUMS" -o "$tmp/SHA256SUMS"
(cd "$tmp" && grep ' docker-compose.yml$' SHA256SUMS | sha256sum -c -)
image="$(env -u OMI_IMAGE docker compose -f "$tmp/docker-compose.yml" config --images | grep '^ghcr.io/openmodelindex/omi-node@sha256:')"
[[ "$image" =~ ^ghcr\.io/openmodelindex/omi-node@sha256:[a-f0-9]{64}$ ]]
docker pull "$image"

start() {
    docker run -d --name "$1" --network "$2" -e OMI_NAME=replication-test \
      -e OMI_PEERS= -e OMI_BACKUP_HOURS=0 "$image" >/dev/null
    for n in $(seq 1 60); do
        if docker exec "$1" omi status --json 2>/dev/null | grep -q '"running": true'; then
            return 0
        fi
        sleep 2
    done
    docker logs --tail 80 "$1" >&2
    return 1
}
start "$a" bridge
# Read the public relay's current baseline with a standard Nostr REQ. No EVENT
# is published. Check the baseline as a subset because the live catalog can grow.
printf '%s\n' '{"kinds":[2003,7864,1985],"limit":100000}' |
    timeout 120 docker exec -i "$a" /opt/omi/bin/nak req "$peer" > "$tmp/remote.jsonl"
python3 - "$tmp/remote.jsonl" <<'PY'
import collections,json,sys
e=[json.loads(l) for l in open(sys.argv[1]) if l.strip()]
assert e and all(isinstance(x,dict) and 'id' in x and x['kind'] in (2003,7864,1985) for x in e), 'No usable remote baseline'
print('Remote baseline:', dict(collections.Counter(x['kind'] for x in e)))
assert any(x['kind'] in (2003,7864) for x in e), 'No model listings'
PY
# No peer remains configured, so the container's recurring sync has no target.
# A fresh node has no author key and no local events to send.
timeout 360 docker exec "$a" omi sync --peer "$peer" --force --quiet --json > "$tmp/sync.json"
cat "$tmp/sync.json"
python3 - "$tmp/sync.json" <<'PY'
import json,sys
r=json.load(open(sys.argv[1]))
assert len(r)==1 and r[0]['status']=='complete', r
PY
docker exec "$a" omi export --out /data/replication-test
mkdir "$tmp/replica"
docker cp "$a:/data/replication-test/." "$tmp/replica/"
snapshot="$(find "$tmp/replica" -maxdepth 1 -name '*.jsonl' -type f)"
manifest="$(find "$tmp/replica" -maxdepth 1 -name '*.manifest.json' -type f)"
test -s "$snapshot"
test -s "$manifest"
python3 - "$tmp/remote.jsonl" "$snapshot" <<'PY'
import json,sys
def ids(p): return {json.loads(l)['id'] for l in open(p) if l.strip()}
baseline, replica=map(ids,sys.argv[1:])
assert baseline <= replica, 'Missing remote records: %s' % len(baseline-replica)
print('PASS: independent replica contains all %d baseline IDs (%d total)' % (len(baseline),len(replica)))
PY
# Turn off the initial replica and restore a fresh node with no network at all.
docker stop "$a" >/dev/null
start "$b" none
# Docker copies into the container as root; these files contain public metadata only.
chmod 644 "$snapshot" "$manifest"
docker cp "$snapshot" "$b:/tmp/restore.jsonl"
docker cp "$manifest" "$b:/tmp/restore.manifest.json"
timeout 300 docker exec "$b" omi import /tmp/restore.jsonl --manifest /tmp/restore.manifest.json
docker exec "$b" omi export --out /data/replication-test
mkdir "$tmp/restored"
docker cp "$b:/data/replication-test/." "$tmp/restored/"
restored="$(find "$tmp/restored" -maxdepth 1 -name '*.jsonl' -type f)"
python3 - "$snapshot" "$restored" <<'PY'
import json,sys
def events(p): return {x['id']:x for x in (json.loads(l) for l in open(p) if l.strip())}
a,b=map(events,sys.argv[1:])
assert a==b, 'Restored event objects differ'
print('PASS: offline restoration preserved %d original signed events exactly' % len(a))
PY
echo 'Scope: remote-to-local reconciliation and offline restore only. No production writes, permanent peer, or cross-host contribution tested.'
