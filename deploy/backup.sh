#!/bin/sh
# Write one snapshot of this node and prune old ones. Run by omi-backup.service as the
# omi user; safe to run by hand at any time (the relay can keep running).
#
#   backup.sh [--home DIR] [--out DIR] [--keep-days N] [--keep-min N]
#
# Defaults come from the environment (/etc/default/omi):
#   OMI_HOME (/var/lib/omi/node), OMI_BACKUP_DIR (/var/lib/omi/backups),
#   OMI_BACKUP_KEEP_DAYS (14). The newest --keep-min snapshots (3) are never deleted.
#
# A snapshot is two files: omi-snapshot-<UTC time>.jsonl.gz and .manifest.json. They hold
# only public signed events, never keys. Copy them off the host (see DEPLOYMENT.md).
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
PREFIX="${OMI_PREFIX:-$(dirname "$HERE")}"
HOME_DIR="${OMI_HOME:-/var/lib/omi/node}"
OUT="${OMI_BACKUP_DIR:-/var/lib/omi/backups}"
KEEP_DAYS="${OMI_BACKUP_KEEP_DAYS:-14}"
KEEP_MIN=3

while [ $# -gt 0 ]; do
  case "$1" in
    --home) HOME_DIR="$2"; shift 2 ;;
    --out) OUT="$2"; shift 2 ;;
    --keep-days) KEEP_DAYS="$2"; shift 2 ;;
    --keep-min) KEEP_MIN="$2"; shift 2 ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) echo "backup.sh: unknown option $1" >&2; exit 1 ;;
  esac
done

OMI="$PREFIX/bin/omi"
[ -x "$OMI" ] || OMI="$(command -v omi)" || { echo "backup.sh: cannot find omi" >&2; exit 1; }
mkdir -p "$OUT"

"$OMI" --home "$HOME_DIR" export --gzip --out "$OUT"

# Prune: manifests older than KEEP_DAYS, except the newest KEEP_MIN. Each manifest's
# snapshot file is removed with it. Names sort by time (UTC stamp in the name).
ls -1 "$OUT" | grep -E '^omi-snapshot-[0-9TZ]+\.manifest\.json$' | sort -r | tail -n +"$((KEEP_MIN + 1))" |
while IFS= read -r m; do
  if [ -n "$(find "$OUT/$m" -mtime +"$KEEP_DAYS" 2>/dev/null)" ]; then
    base="${m%.manifest.json}"
    rm -f "$OUT/$m" "$OUT/$base.jsonl.gz" "$OUT/$base.jsonl"
    echo "pruned $base"
  fi
done
# Leftovers of an interrupted export.
find "$OUT" -maxdepth 1 -name 'omi-snapshot-*.partial' -mmin +120 -exec rm -f {} + 2>/dev/null || true
