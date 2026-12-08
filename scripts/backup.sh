#!/usr/bin/env bash
set -Eeuo pipefail

umask 077

BACKUP_ROOT="${BACKUP_ROOT:-./backups}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_DIR="${1:-${BACKUP_ROOT}/${TIMESTAMP}}"
QUIESCE_APP="${BACKUP_QUIESCE_APP:-False}"

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
backup_name="$(basename -- "${BACKUP_DIR}")"
case "${backup_name}" in
  ''|.|..|/) echo "Specify a backup directory name." >&2; exit 2 ;;
esac
backup_parent="$(dirname -- "${BACKUP_DIR}")"
mkdir -p -- "${backup_parent}"
backup_parent="$(cd -- "${backup_parent}" && pwd -P)"
BACKUP_DIR="${backup_parent}/${backup_name}"
if [[ -L "${BACKUP_DIR}" || -e "${BACKUP_DIR}" && ! -d "${BACKUP_DIR}" ]]; then
  echo "Backup destination must be a new or empty directory: ${BACKUP_DIR}" >&2
  exit 2
fi
if [[ -d "${BACKUP_DIR}" && -n "$(ls -A -- "${BACKUP_DIR}")" ]]; then
  echo "Backup destination is already in use: ${BACKUP_DIR}" >&2
  exit 2
fi
if command -v sha256sum >/dev/null 2>&1; then
  checksum=(sha256sum)
elif command -v shasum >/dev/null 2>&1; then
  checksum=(shasum -a 256)
else
  echo "A SHA-256 checksum tool is required to create a backup." >&2
  exit 2
fi

staging_dir="$(mktemp -d "${backup_parent}/.${backup_name}.partial.XXXXXXXX")"
DB_DUMP="${staging_dir}/postgres.dump"
MEDIA_ARCHIVE="${staging_dir}/media.tar.gz"
MANIFEST="${staging_dir}/manifest.txt"

resume_web=false
resume_cron=false
resume_mail=false
services_to_resume=()
lock_dir=""

resume_services() {
  if (( ${#services_to_resume[@]} > 0 )); then
    docker compose start "${services_to_resume[@]}" >/dev/null || return 1
    services_to_resume=()
  fi
}

cleanup() {
  local status=$?
  resume_services || status=1
  if [[ -n "${lock_dir}" ]]; then rmdir -- "${lock_dir}" || status=1; fi
  if [[ -n "${staging_dir}" ]]; then rm -rf -- "${staging_dir}" || status=1; fi
  exit "${status}"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

if [[ "${QUIESCE_APP}" == "True" ]]; then
  # Two backups must not restart writers in the middle of each other's snapshot.
  if command -v flock >/dev/null 2>&1; then
    exec 9<"${script_dir}/.."
    flock -n 9 || { echo "Another quiesced backup is in progress." >&2; exit 1; }
  else
    fallback_lock="${script_dir}/../.sto-quiesced-backup.lock"
    mkdir -- "${fallback_lock}" || { echo "Cannot acquire backup lock: ${fallback_lock}" >&2; exit 1; }
    lock_dir="${fallback_lock}"
  fi
  running_services="$(docker compose ps --services --filter status=running)"

  if grep -qx "web" <<<"${running_services}"; then
    resume_web=true
    services_to_resume+=(web)
  fi
  if grep -qx "cron" <<<"${running_services}"; then
    resume_cron=true
    services_to_resume+=(cron)
  fi
  if grep -qx "mail" <<<"${running_services}"; then
    resume_mail=true
    services_to_resume+=(mail)
  fi

  if (( ${#services_to_resume[@]} > 0 )); then
    echo "Stopping running application services for a DB/media-consistent backup..."
    docker compose stop "${services_to_resume[@]}" >/dev/null
  else
    echo "Application services are already stopped; taking backup without changing their state."
  fi
fi

echo "Backing up PostgreSQL..."
docker compose exec -T db sh -ceu '
  pg_dump \
    --format=custom \
    --no-owner \
    --no-privileges \
    -U "$POSTGRES_USER" \
    -d "$POSTGRES_DB"
' > "${DB_DUMP}"

echo "Backing up media volume..."
docker compose run --rm -T --no-deps --entrypoint python web -c '
import sys
import tarfile

with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz") as archive:
    archive.add("/app/media", arcname=".")
' > "${MEDIA_ARCHIVE}"
resume_services

GIT_COMMIT="$(git rev-parse HEAD 2>/dev/null || printf 'unknown')"
cat > "${MANIFEST}" <<EOF
created_at_utc=${TIMESTAMP}
git_commit=${GIT_COMMIT}
database_dump=postgres.dump
media_archive=media.tar.gz
quiesced_app=${QUIESCE_APP}
web_was_running=${resume_web}
cron_was_running=${resume_cron}
mail_was_running=${resume_mail}
EOF

(cd "${staging_dir}" && "${checksum[@]}" postgres.dump media.tar.gz manifest.txt > SHA256SUMS)
bash "${script_dir}/verify_backup.sh" "${staging_dir}"

# Rename on the same filesystem. Do not move our directory *into* an existing
# destination if another backup has already won publication.
if mv --version >/dev/null 2>&1; then
  mv -T -- "${staging_dir}" "${BACKUP_DIR}"
else
  python3 -c 'import os, sys; os.rename(sys.argv[1], sys.argv[2])' "${staging_dir}" "${BACKUP_DIR}"
fi
staging_dir=""

echo "Backup created: ${BACKUP_DIR}"
echo "Copy this directory to encrypted off-host storage and test restores regularly."
