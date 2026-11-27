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
# rolling back the whole box. The newest $keep are kept (with this one): "14 days" let 25
# dumps of ~1.3 GB fill the 38 GB disk on 2026-11-27, and Postgres stopped with it. A
# deploy that would leave less than $min_free_gb GB free stops before dumping: a failed
# deploy is better than a full disk.
keep="${TOPSCOUT_KEEP_DUMPS:-3}"
min_free_gb="${TOPSCOUT_MIN_FREE_GB:-5}"
if [ -n "$("${compose[@]}" ps -q db 2>/dev/null)" ]; then
  mkdir -p backups
  shopt -s nullglob
  dumps=(backups/pre-deploy-*.dump)  # the name starts with its UTC time: sorted oldest first
  shopt -u nullglob
  expect=0
  [ "${#dumps[@]}" -eq 0 ] || expect="$(stat -c %s "${dumps[-1]}")"
  for old in "${dumps[@]:0:$(( ${#dumps[@]} >= keep ? ${#dumps[@]} - keep + 1 : 0 ))}"; do
    rm -f -- "$old" && echo "removed old dump: $old"
  done
  # The new dump is about as big as the last one, plus room for the database to grow.
  free=$(df --output=avail -B1 backups | tail -n 1)
  need=$(( expect + expect / 5 + min_free_gb * 1024 * 1024 * 1024 ))
  if [ "$free" -lt "$need" ]; then
    echo "not deploying: $((free / 1024 / 1024)) MB free, a dump needs about" \
      "$((expect / 1024 / 1024)) MB and $min_free_gb GB must stay free (see docs/runbook.md)" >&2
    exit 1
  fi
  dump="backups/pre-deploy-$(date -u +%Y%m%dT%H%M%SZ)-${tag:0:7}.dump"
  if ! "${compose[@]}" exec -T db pg_dump -U topscout -Fc topscout > "$dump"; then
    rm -f -- "$dump"
    echo "not deploying: the pre-deploy dump failed" >&2
    exit 1
  fi
  echo "pre-deploy dump: $dump ($(du -h "$dump" | cut -f1)); $(df -h --output=avail backups | tail -n 1 | tr -d ' ') free"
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
