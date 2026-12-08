#!/usr/bin/env bash
set -Eeuo pipefail

if [[ $# -ne 1 ]]; then
  echo "Usage: RESTORE_CONFIRM=YES $0 <backup-directory>" >&2
  exit 2
fi

BACKUP_DIR="$1"
DB_DUMP="${BACKUP_DIR}/postgres.dump"
MEDIA_ARCHIVE="${BACKUP_DIR}/media.tar.gz"
SCRIPT_DIR="$(cd -- "$(dirname -- "$0")" && pwd)"

if [[ "${RESTORE_CONFIRM:-}" != "YES" ]]; then
  echo "Refusing destructive restore. Re-run with RESTORE_CONFIRM=YES." >&2
  exit 2
fi

echo "Verifying backup before stopping application processes..."
bash "${SCRIPT_DIR}/verify_backup.sh" "${BACKUP_DIR}"

echo "Stopping application processes before restore..."
docker compose stop web cron mail >/dev/null

echo "Ensuring PostgreSQL and Redis are running..."
docker compose up -d db redis >/dev/null

until docker compose exec -T db sh -ceu 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >/dev/null 2>&1; do
  sleep 2
done

echo "Recreating PostgreSQL database..."
docker compose exec -T db sh -ceu '
  dropdb --if-exists --force --maintenance-db=postgres -U "$POSTGRES_USER" "$POSTGRES_DB"
  createdb --maintenance-db=postgres -U "$POSTGRES_USER" "$POSTGRES_DB"
'

echo "Restoring PostgreSQL dump..."
docker compose exec -T db sh -ceu '
  pg_restore \
    --single-transaction \
    --exit-on-error \
    --no-owner \
    --no-privileges \
    -U "$POSTGRES_USER" \
    -d "$POSTGRES_DB"
' < "${DB_DUMP}"

echo "Restoring media volume..."
docker compose run --rm -T --no-deps --entrypoint python web \
  -c "$(<"${SCRIPT_DIR}/backup_media.py")" restore < "${MEDIA_ARCHIVE}"

echo "Applying migrations for the currently deployed code..."
docker compose run --rm migrate

echo "Starting application..."
# DB/Redis are already running and migrations succeeded above. Avoid invoking
# the one-shot migrate dependency a second time just to resume web/cron.
docker compose up -d --no-deps web cron mail

echo "Restore completed. Verify the site, recent appointments, and protected media before reopening traffic."
