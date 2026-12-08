#!/usr/bin/env bash
set -Eeuo pipefail

if [[ "${CI_BACKUP_RESTORE_SMOKE:-}" != "YES" ]]; then
  echo "Refusing destructive smoke test. Set CI_BACKUP_RESTORE_SMOKE=YES." >&2
  exit 2
fi

# Always use a fresh namespace; never operate on the caller's deployment.
export COMPOSE_PROJECT_NAME="sto-ci-smoke-$(date +%s)-$$"
export COMPOSE_PATH_SEPARATOR=,
export COMPOSE_FILE=docker-compose.yml,docker-compose.smoke.yml
docker compose config --quiet
mkdir -p ./backups
backup_root_abs="$(cd ./backups && pwd -P)"
smoke_dir="$(mktemp -d "${backup_root_abs}/ci-smoke.XXXXXX")"
BACKUP_DIR="${smoke_dir}/complete"
rejected_dir="${smoke_dir}/incomplete"
cleanup() {
  docker compose down -v --remove-orphans >/dev/null 2>&1 || true
  if [[ "${smoke_dir}" == "${backup_root_abs}"/ci-smoke.* ]]; then
    rm -rf -- "${smoke_dir}"
  fi
}
trap cleanup EXIT

echo "Disposable Compose project: ${COMPOSE_PROJECT_NAME}"
echo "Verifying that a failed dump is never published..."
if COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME}-offline" bash scripts/backup.sh "${smoke_dir}/interrupted"; then
  echo "Backup unexpectedly succeeded without its database." >&2
  exit 1
fi
test ! -e "${smoke_dir}/interrupted"
docker compose build web
echo "Starting disposable PostgreSQL and Redis..."
docker compose up -d db redis >/dev/null
until docker compose exec -T db sh -ceu 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >/dev/null 2>&1; do
  sleep 1
done

echo "Applying migrations and creating an appointment with a real image..."
docker compose run --rm migrate >/dev/null
docker compose run --rm --no-deps web python manage.py shell -c 'from scripts.backup_restore_fixture import seed; seed()' >/dev/null

# Backup must resume web without starting a cron that was stopped beforehand.
docker compose up -d web cron mail >/dev/null
docker compose stop cron mail >/dev/null
mkdir "${BACKUP_DIR}"
BACKUP_QUIESCE_APP=True bash scripts/backup.sh "${BACKUP_DIR}" >/dev/null
running_services="$(docker compose ps --services --filter status=running)"
grep -qx "web" <<<"${running_services}"
if grep -Eq '^(cron|mail)$' <<<"${running_services}"; then
  echo "Backup incorrectly started a background service that was stopped beforehand." >&2
  exit 1
fi

echo "Mutating the appointment, user and image after backup..."
docker compose run --rm --no-deps web python manage.py shell -c 'from scripts.backup_restore_fixture import mutate; mutate()' >/dev/null
if bash scripts/backup.sh "${BACKUP_DIR}"; then
  echo "Backup overwrote an existing snapshot." >&2
  exit 1
fi

web_id="$(docker compose ps -q web)"
web_started="$(docker inspect --format '{{.State.StartedAt}}' "${web_id}")"
expect_rejected_restore() {
  echo "Checking rejected backup: $1"
  if RESTORE_CONFIRM=YES bash scripts/restore.sh "${rejected_dir}"; then
    echo "Restore accepted an incomplete backup: $1" >&2
    exit 1
  fi
  test "$(docker inspect --format '{{.State.StartedAt}}' "${web_id}")" = "${web_started}"
  docker compose exec -T web python manage.py shell -c 'from scripts.backup_restore_fixture import verify_current; verify_current()' >/dev/null
}

rehash_fixture() {
  if command -v sha256sum >/dev/null 2>&1; then
    (cd "${rejected_dir}" && sha256sum postgres.dump media.tar.gz manifest.txt > SHA256SUMS)
  else
    (cd "${rejected_dir}" && shasum -a 256 postgres.dump media.tar.gz manifest.txt > SHA256SUMS)
  fi
}

cp -R "${BACKUP_DIR}" "${rejected_dir}"
rm -- "${rejected_dir}/SHA256SUMS"
expect_rejected_restore "missing checksums"
head -n 1 "${BACKUP_DIR}/SHA256SUMS" > "${rejected_dir}/SHA256SUMS"
expect_rejected_restore "only one file covered by checksums"

cp "${BACKUP_DIR}/SHA256SUMS" "${rejected_dir}/SHA256SUMS"
archive_bytes="$(wc -c < "${BACKUP_DIR}/media.tar.gz")"
head -c "$((archive_bytes - 8))" "${BACKUP_DIR}/media.tar.gz" > "${rejected_dir}/media.tar.gz"
expect_rejected_restore "truncated photo archive"
rehash_fixture
expect_rejected_restore "truncated gzip with matching checksums"

cp "${BACKUP_DIR}/media.tar.gz" "${rejected_dir}/media.tar.gz"
head -c 32 "${BACKUP_DIR}/postgres.dump" > "${rejected_dir}/postgres.dump"
rehash_fixture
expect_rejected_restore "truncated database dump with matching checksums"

echo "Restoring disposable backup..."
RESTORE_CONFIRM=YES bash scripts/restore.sh "${BACKUP_DIR}"

echo "Verifying database relations, exact image bytes and protected media access..."
docker compose run --rm --no-deps web python manage.py shell -c 'from scripts.backup_restore_fixture import verify; verify()'
echo "Backup/restore smoke test passed."
