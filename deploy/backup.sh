#!/usr/bin/env bash
# Nightly backup: Postgres dump + the uploaded files volume, kept for KEEP_DAYS days.
# Run from the repo root on the server; DEPLOY.md shows the cron line.
#
#   ./deploy/backup.sh
#
# Restore the database:
#   gunzip -c backups/db-YYYYMMDD-HHMM.sql.gz | docker compose -f docker-compose.prod.yml exec -T db psql -U vq -d vq
set -euo pipefail

cd "$(dirname "$0")/.."
KEEP_DAYS="${KEEP_DAYS:-14}"
DIR="${BACKUP_DIR:-$PWD/backups}"
STAMP="$(date +%Y%m%d-%H%M)"
COMPOSE="docker compose -f docker-compose.prod.yml"
mkdir -p "$DIR"

$COMPOSE exec -T db pg_dump -U vq -d vq --no-owner | gzip > "$DIR/db-$STAMP.sql.gz.part"
mv "$DIR/db-$STAMP.sql.gz.part" "$DIR/db-$STAMP.sql.gz"

# Voice notes, photos and PDFs (only used while STORAGE_BACKEND=local).
$COMPOSE exec -T app tar -czf - -C /data . > "$DIR/files-$STAMP.tar.gz.part"
mv "$DIR/files-$STAMP.tar.gz.part" "$DIR/files-$STAMP.tar.gz"

find "$DIR" -name 'db-*.sql.gz' -mtime +"$KEEP_DAYS" -delete
find "$DIR" -name 'files-*.tar.gz' -mtime +"$KEEP_DAYS" -delete
echo "backup ok: $DIR/db-$STAMP.sql.gz"
