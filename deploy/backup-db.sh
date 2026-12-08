#!/usr/bin/env bash
# Daily compressed PostgreSQL backup script with 14-day retention.
# Schedule via cron on your Dell server:
#   0 3 * * * /opt/kreuu/deploy/backup-db.sh >> /var/log/kreuu-backup.log 2>&1

set -euo pipefail

APP_DIR="${APP_DIR:-/opt/kreuu}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/kreuu}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"

mkdir -p "$BACKUP_DIR"

cd "$APP_DIR"
docker compose -f docker-compose.prod.yml exec -T db \
  pg_dump -U kreuu_user -d kreuu_db --no-owner --no-acl \
  | gzip -9 > "${BACKUP_DIR}/kreuu_${STAMP}.sql.gz"

find "$BACKUP_DIR" -type f -name 'kreuu_*.sql.gz' -mtime +"$RETENTION_DAYS" -delete

echo "[$(date -u +%FT%TZ)] Backup written: ${BACKUP_DIR}/kreuu_${STAMP}.sql.gz"
