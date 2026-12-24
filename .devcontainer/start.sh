#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ "${CODESPACES:-}" != true ]]; then
  echo "For GitHub Codespaces only. Locally run docker compose up -d --build web."
  exit 1
fi
umask 077
if [[ -z "${CODESPACE_NAME:-}" && -f .env ]]; then
  # SSH shells may omit CODESPACE_NAME while the lifecycle hook receives it.
  CODESPACE_NAME=$(sed -n 's|^SUTOCH_PGDATA=/workspaces/\.sutoch-\([a-z0-9-]*\)/pg16$|\1|p' .env)
fi
: "${CODESPACE_NAME:?Open the Codespaces terminal for initial setup}"
state="/workspaces/.sutoch-${CODESPACE_NAME}"
mkdir -p "$state"
chmod 700 "$state"
origin="https://${CODESPACE_NAME}-8000.${GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN:-app.github.dev}"
if [[ ! -f .env ]]; then
  if [[ -d "$state/pg16" && ! -s "$state/password" ]]; then
    echo "Existing database detected. Recover the previous password before continuing." >&2
    exit 1
  fi
  if [[ ! -s "$state/password" ]]; then
    openssl rand -hex 24 > "$state/password"
  fi
  cat > .env <<EOF
COMPOSE_FILE=docker-compose.yml:.devcontainer/compose.yaml
POSTGRES_USER=booking
POSTGRES_DB=booking
POSTGRES_PASSWORD=$(cat "$state/password")
SUTOCH_PGDATA=$state/pg16
PUBLIC_ORIGIN=$origin
EOF
fi
if ! grep -Fxq "SUTOCH_PGDATA=$state/pg16" .env || ! grep -Fxq "PUBLIC_ORIGIN=$origin" .env ||
   ! grep -Fxq 'COMPOSE_FILE=docker-compose.yml:.devcontainer/compose.yaml' .env; then
  echo "Unexpected .env. Check this workspace before starting." >&2
  exit 1
fi
for attempt in {1..60}; do
  if docker info >/dev/null 2>&1; then break; fi
  sleep 1
done
docker compose config --quiet
chmod 600 .env
if [[ -f "$state/password" ]]; then chmod 600 "$state/password"; fi
docker compose up -d --wait --wait-timeout 120 db web
echo "Сайт готов: $origin"
