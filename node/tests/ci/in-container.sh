#!/usr/bin/env bash
# Runs inside a clean Debian/Ubuntu container (as root) started by the Linux CI workflow,
# with the repository mounted read-only at /src. Used for two things:
#   1. verifying the documented build dependencies on a clean image, and
#   2. measuring install and operation under memory/CPU limits (docker --memory/--cpus).
#
#   bash /src/node/tests/ci/in-container.sh build    # deps + install.sh from source + conformance
#   bash /src/node/tests/ci/in-container.sh run      # deps + install.sh with /strfry + conformance
#
# Environment: OMI_JOBS (optional --jobs for install.sh), SKIP_CONFORMANCE=1, SCALE_EVENTS=file.
# Writes /out/result.txt with one key=value per line.
set -uo pipefail
MODE="${1:-build}"
OUT=/out; mkdir -p "$OUT"
RES="$OUT/result.txt"; : > "$RES"
rec() { echo "$1=$2" | tee -a "$RES"; }
CG=/sys/fs/cgroup
peak() { cat "$CG/memory.peak" 2>/dev/null || echo unknown; }
mib() { case "$1" in ''|unknown|max) echo "$1" ;; *) echo "$(( $1 / 1048576 ))MiB" ;; esac; }
ooms() { awk '/^oom_kill /{print $2}' "$CG/memory.events" 2>/dev/null || echo unknown; }
now() { date +%s; }

. /etc/os-release
rec image "$ID-$VERSION_ID"
rec arch "$(uname -m)"
rec memory_limit "$(mib "$(cat "$CG/memory.max" 2>/dev/null || echo unknown)")"
rec cpu_limit "$(cat "$CG/cpu.max" 2>/dev/null || echo unknown)"
rec nproc "$(nproc)"

# Work on a writable copy; /src is read-only.
cp -a /src /work
cd /work

T=$(now)
if bash node/scripts/deps-debian.sh --install > "$OUT/apt.log" 2>&1; then rec deps ok; else rec deps FAILED; tail -n 30 "$OUT/apt.log"; exit 1; fi
rec deps_seconds $(( $(now) - T ))
rec python "$(python3 --version 2>&1)"
rec gcc "$(g++ --version | head -n 1)"

ARGS=(--prefix /opt/omi)
[ -n "${OMI_JOBS:-}" ] && ARGS+=(--jobs "$OMI_JOBS")
[ "$MODE" = run ] && ARGS+=(--strfry-binary /strfry)
T=$(now)
if sh node/install.sh "${ARGS[@]}" > "$OUT/install.log" 2>&1; then rec install ok; else rec install FAILED; fi
rec install_seconds $(( $(now) - T ))
rec install_jobs "$(sed -n 's/.*with \([0-9]*\) parallel jobs.*/\1/p' "$OUT/install.log")"
rec peak_memory_after_install "$(mib "$(peak)")"
rec oom_kills_after_install "$(ooms)"
cp /opt/omi/src/strfry-build.log "$OUT/" 2>/dev/null
if ! grep -q '^install=ok' "$RES"; then tail -n 40 "$OUT/install.log"; tail -n 40 "$OUT/strfry-build.log" 2>/dev/null; exit 1; fi
[ "$MODE" = build ] && cp /opt/omi/bin/strfry "$OUT/strfry"

if [ "${SKIP_CONFORMANCE:-0}" != 1 ]; then
  T=$(now)
  STRFRY_BINARY=/opt/omi/bin/strfry NAK_BINARY=/opt/omi/bin/nak BASE_PORT=17700 \
    bash node/tests/conformance.sh > "$OUT/conformance.log" 2>&1
  RC=$?
  rec conformance "$(grep '^== RESULT' "$OUT/conformance.log" | sed 's/^== RESULT //') exit=$RC"
  rec conformance_seconds $(( $(now) - T ))
  [ "$RC" -eq 0 ] || grep -E 'FAIL|failed' "$OUT/conformance.log"
fi
if [ -n "${SCALE_EVENTS:-}" ]; then
  T=$(now)
  bash node/tests/scale.sh /opt/omi "$SCALE_EVENTS" 17800 > "$OUT/scale.log" 2>&1
  RC=$?
  rec scale "$(grep '^== SCALE RESULT' "$OUT/scale.log" | sed 's/^== SCALE RESULT //') exit=$RC"
  rec scale_seconds $(( $(now) - T ))
  cat "$OUT/scale.log"
fi
rec peak_memory_total "$(mib "$(peak)")"
rec oom_kills_total "$(ooms)"
grep -q 'FAILED\|exit=[1-9]' "$RES" && exit 1
exit 0
