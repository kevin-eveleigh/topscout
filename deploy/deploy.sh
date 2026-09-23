#!/usr/bin/env bash
# Deploy one image tag on the VPS, rolling back to the previous tag if the API isn't
# healthy within 90 s (D16). Run from CI over SSH:  deploy/deploy.sh <tag>
set -euo pipefail
cd "$(dirname "$0")/.."

tag="${1:?usage: deploy.sh <image tag>}"
previous="$(cat .deployed-tag 2>/dev/null || true)"
compose=(docker compose -f compose.prod.yaml)

up() {
  # TOPSCOUT_SKIP_PULL=1 only for rehearsals with locally built images.
  [ -n "${TOPSCOUT_SKIP_PULL:-}" ] || TOPSCOUT_TAG="$1" "${compose[@]}" pull --quiet
  TOPSCOUT_TAG="$1" "${compose[@]}" up -d --remove-orphans
}

healthy() {
  for _ in $(seq 1 45); do
    status="$(docker inspect --format '{{.State.Health.Status}}' "$("${compose[@]}" ps -q api)" 2>/dev/null || true)"
    [ "$status" = "healthy" ] && return 0
    sleep 2
  done
  return 1
}

echo "deploying $tag (previous: ${previous:-none})"
if up "$tag" && healthy; then
  echo "$tag" > .deployed-tag
  echo "deployed $tag"
  exit 0
fi

echo "api not healthy on $tag" >&2
"${compose[@]}" logs --tail 50 migrate api >&2 || true
if [ -n "$previous" ]; then
  echo "rolling back to $previous" >&2
  up "$previous" && healthy && echo "rolled back to $previous" >&2
fi
exit 1
