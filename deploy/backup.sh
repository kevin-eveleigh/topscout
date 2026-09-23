#!/usr/bin/env bash
# Nightly Postgres backup, run by cron on the VPS (see docs/runbook.md). Writes a dump to
# ./backups (a week kept on the box) and, when RESTIC_REPOSITORY is set, copies it off the
# box with restic. Without restic the backup is NOT off-box, and it says so.
set -euo pipefail
cd "$(dirname "$0")/.."
compose=(docker compose -f "${TOPSCOUT_COMPOSE_FILE:-compose.prod.yaml}")

mkdir -p backups
file="backups/topscout-$(date -u +%Y%m%dT%H%M%SZ).dump"
"${compose[@]}" exec -T db pg_dump -U topscout -Fc topscout > "$file"
echo "dumped $(du -h "$file" | cut -f1) to $file"
find backups -name 'topscout-*.dump' -mtime +7 -delete

if [ -n "${RESTIC_REPOSITORY:-}" ]; then
  restic backup --quiet --tag topscout "$file"
  restic forget --quiet --tag topscout --keep-daily 30 --keep-weekly 12 --prune
  echo "copied off-box to $RESTIC_REPOSITORY"
else
  echo "warning: RESTIC_REPOSITORY is not set, so this backup is NOT off-box" >&2
fi
