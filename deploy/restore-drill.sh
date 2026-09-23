#!/usr/bin/env bash
# Restore a dump into a throwaway database and check what came back. A backup only counts
# once a restore from it has worked (design: "one restore drill done").
set -euo pipefail
cd "$(dirname "$0")/.."
dump="${1:?usage: restore-drill.sh <dump file>}"
compose=(docker compose -f "${TOPSCOUT_COMPOSE_FILE:-compose.prod.yaml}")
db=(exec -T db)

"${compose[@]}" "${db[@]}" dropdb -U topscout --if-exists topscout_drill
"${compose[@]}" "${db[@]}" createdb -U topscout topscout_drill
"${compose[@]}" "${db[@]}" pg_restore -U topscout -d topscout_drill --no-owner --exit-on-error < "$dump"
"${compose[@]}" "${db[@]}" psql -U topscout -d topscout_drill -At -F ' ' -c "
  SELECT 'revision', version_num FROM alembic_version
  UNION ALL SELECT 'seasons', count(*)::text FROM season
  UNION ALL SELECT 'appearances', count(*)::text FROM appearance
  UNION ALL SELECT 'market_listings', count(*)::text FROM market_listing
  UNION ALL SELECT 'projections', count(*)::text FROM player_round_projection;"
"${compose[@]}" "${db[@]}" dropdb -U topscout topscout_drill
echo "restore drill passed: $dump"
