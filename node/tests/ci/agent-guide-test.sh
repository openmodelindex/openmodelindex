#!/usr/bin/env bash
# Follows docs/agent.md as a newcomer would, on a throwaway runner, with the PUBLISHED release:
# the latest GitHub release's docker-compose.yml and its checksum, the public ghcr.io image pulled
# without logging in, the default peer (wss://piraitebay.com). No domain, so plain HTTP on port 80.
# Checks the guide still contains the commands run here, so the two cannot drift apart silently.
set -uo pipefail
exec </dev/null
REPO="$(cd "$(dirname "$0")/../../.." && pwd)"
GUIDE="$REPO/docs/agent.md"
PASS=0; FAIL=0; FAILED=()
check() { if [ "$2" = "$3" ]; then PASS=$((PASS+1)); echo "  PASS $1"; else FAIL=$((FAIL+1)); FAILED+=("$1"); echo "  FAIL $1 (got '$2', want '$3')"; fi; }
wait_for() { local t="$1"; shift; local i; for ((i=0; i<t; i++)); do "$@" >/dev/null 2>&1 && { echo yes; return; }; sleep 1; done; echo no; }
cleanup() { (cd /opt/omi 2>/dev/null && sudo docker compose down -v >/dev/null 2>&1); sudo rm -rf /opt/omi; }
trap cleanup EXIT

echo "== the guide still says what this test runs"
for line in \
  'sudo curl -fsSLO https://github.com/openmodelindex/openmodelindex/releases/latest/download/docker-compose.yml' \
  'sudo curl -fsSLO https://github.com/openmodelindex/openmodelindex/releases/latest/download/SHA256SUMS' \
  "grep ' docker-compose.yml\$' SHA256SUMS | sha256sum -c -" \
  'cd /opt/omi && sudo docker compose up -d' \
  "sudo docker compose exec omi omi status | grep -E 'events|peer'"; do
  check "guide contains: $line" "$(grep -cF -- "$line" "$GUIDE" | awk '{print ($1>0)?"yes":"no"}')" yes
done

echo "== section 4: read-only checks"
check "architecture supported" "$(case "$(uname -m)" in x86_64|aarch64) echo yes;; *) echo no;; esac)" yes
check "docker compose v2 present" "$(docker compose version >/dev/null 2>&1 && echo yes || echo no)" yes
check "nothing listens on 80/443" "$(sudo ss -ltnH '( sport = :80 or sport = :443 )' | wc -l | tr -d ' ')" 0

echo "== section 7: install from the latest release"
docker logout ghcr.io >/dev/null 2>&1 || true
sudo mkdir -p /opt/omi && cd /opt/omi
sudo curl -fsSLO https://github.com/openmodelindex/openmodelindex/releases/latest/download/docker-compose.yml
sudo curl -fsSLO https://github.com/openmodelindex/openmodelindex/releases/latest/download/SHA256SUMS
check "compose file checksum" "$(grep ' docker-compose.yml$' SHA256SUMS | sha256sum -c - 2>&1)" "docker-compose.yml: OK"
check "compose pins the image by digest" "$(grep -c 'omi-node@sha256:' docker-compose.yml)" 1
sudo tee /opt/omi/.env >/dev/null <<'ENV'
OMI_NAME=agent-guide-ci
ENV
sudo chmod 600 /opt/omi/.env

echo "== section 8: start"
cd /opt/omi && sudo docker compose up -d 2>&1 | tail -3
check "image pulled without logging in" "$(sudo docker compose images omi -q | wc -l | tr -d ' ')" 1

echo "== section 10: verify"
check "omi healthy" "$(wait_for 180 sh -c '[ "$(sudo docker inspect --format "{{.State.Health.Status}}" "$(sudo docker compose ps -q omi)")" = healthy ]')" yes
check "search page answers 200" "$(curl -fsS -o /dev/null -w '%{http_code}' --max-time 10 http://127.0.0.1/)" 200
check "NIP-11 names the node" "$(curl -fsS --max-time 10 -H 'Accept: application/nostr+json' http://127.0.0.1/ | python3 -c 'import json,sys;print(json.load(sys.stdin)["name"])' 2>/dev/null)" agent-guide-ci
events() { sudo docker compose exec -T omi omi status --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["events"])'; }
check "synced events from the default peer" "$(wait_for 600 sh -c "[ \"\$(sudo docker compose exec -T omi omi status --json | python3 -c 'import json,sys;print(json.load(sys.stdin)[\"events\"])')\" -gt 0 ]")" yes
# Events arrive before the sync's verification pass records its final peer status.
peer_sync_complete() { sudo docker compose exec -T omi omi status --json | python3 -c 'import json,sys;d=json.load(sys.stdin)["peers"];sys.exit(0 if d and all(str(v.get("last_status", "")).startswith("complete") for v in d.values()) else 1)'; }
check "peer status complete" "$(wait_for 600 peer_sync_complete)" yes
sudo docker compose exec -T omi omi status | grep -E 'events|peer' | sed 's/^/    /'
check "only 80 and 443 published" "$(sudo docker ps --format '{{.Ports}}' | grep -oE '0\.0\.0\.0:[0-9]+' | sort -u | tr '\n' ' ')" "0.0.0.0:443 0.0.0.0:80 "
if [ "$FAIL" -gt 0 ]; then
  echo "== diagnostics"
  sudo docker compose exec -T omi sh -c 'tail -n 40 /data/node/logs/sync.log 2>/dev/null; ls /data/node/logs' | sed 's/^/    /'
  sudo docker compose logs --tail 60 omi | sed 's/^/    /'
  getent ahosts piraitebay.com | sed 's/^/    /'
  curl -sS -m 10 -o /dev/null -w '    https from runner: %{http_code}\n' https://piraitebay.com/
fi

echo "== RESULT: $PASS passed, $FAIL failed"
for f in "${FAILED[@]}"; do echo "  FAIL $f"; done
[ "$FAIL" -eq 0 ]
