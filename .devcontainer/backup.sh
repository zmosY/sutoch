#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
mkdir -p .sutoch-backups
chmod 700 .sutoch-backups
file=".sutoch-backups/booking-$(date -u +%Y%m%d-%H%M%S).dump"
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc --exclude-table-data=web_sessions' > "$file"
chmod 600 "$file"
docker compose exec -T db pg_restore -l < "$file" >/dev/null
echo "Скачайте файл на компьютер: $file"
