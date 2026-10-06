#!/usr/bin/env bash
# Deploy one image tag on the VPS, rolling back to the previous tag if the API isn't
# healthy within 90 s (D16). Run from CI over SSH:  deploy/deploy.sh <tag>
set -euo pipefail
cd "$(dirname "$0")/.."

tag="${1:?usage: deploy.sh <image tag>}"
previous="$(cat .deployed-tag 2>/dev/null || true)"
compose=(docker compose -f compose.prod.yaml)

image="${TOPSCOUT_IMAGE:-ghcr.io/kevin-eveleigh/topscout}"

up() {
  # TOPSCOUT_SKIP_PULL=1 only for rehearsals with locally built images.
  [ -n "${TOPSCOUT_SKIP_PULL:-}" ] || TOPSCOUT_TAG="$1" "${compose[@]}" pull --quiet
  TOPSCOUT_TAG="$1" "${compose[@]}" up -d --remove-orphans
  # What is running is also `:deployed`, the compose file's default tag: a plain
  # `docker compose up -d` (after editing .env) restarts this version, never an old one.
  docker tag "$image:$1" "$image:deployed"
}

# Each deploy pulls a ~400 MB image and nothing removed the old ones (42 of them, about
# 8 GB, by 2026-10-06). After a good deploy keep the newest three: this tag, the one a
# rollback needs, and one more.
prune_images() {
  docker image ls "$image" --format '{{.CreatedAt}}\t{{.Tag}}' \
    | awk -F'\t' '$2 != "deployed" && $2 != "<none>"' | sort -r | tail -n +4 | cut -f2 \
    | while read -r old; do
        [ "$old" = "$tag" ] || [ "$old" = "$previous" ] || docker image rm "$image:$old" >/dev/null || true
      done
  docker image prune -f >/dev/null || true
}

healthy() {
  for _ in $(seq 1 45); do
    status="$(docker inspect --format '{{.State.Health.Status}}' "$("${compose[@]}" ps -q api)" 2>/dev/null || true)"
    [ "$status" = "healthy" ] && return 0
    sleep 2
  done
  return 1
}

# A pre-deploy dump: the provider's nightly snapshot can't undo one bad migration without
# rolling back the whole box. Kept 14 days.
if [ -n "$("${compose[@]}" ps -q db 2>/dev/null)" ]; then
  mkdir -p backups
  dump="backups/pre-deploy-$(date -u +%Y%m%dT%H%M%SZ)-${tag:0:7}.dump"
  "${compose[@]}" exec -T db pg_dump -U topscout -Fc topscout > "$dump"
  echo "pre-deploy dump: $dump ($(du -h "$dump" | cut -f1))"
  find backups -name 'pre-deploy-*.dump' -mtime +14 -delete
fi

echo "deploying $tag (previous: ${previous:-none})"
if up "$tag" && healthy; then
  # The Caddyfile is a bind mount: `up` doesn't restart Caddy when only the file changed.
  "${compose[@]}" exec -T caddy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile \
    || echo "warning: caddy reload failed; the previous Caddy config stays active" >&2
  echo "$tag" > .deployed-tag
  prune_images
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
