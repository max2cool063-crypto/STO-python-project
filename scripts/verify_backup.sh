#!/usr/bin/env bash
set -Eeuo pipefail

if [[ $# -ne 1 ]]; then
  echo "Usage: $0 <backup-directory>" >&2
  exit 2
fi
backup_dir="$1"
script_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
files=(postgres.dump media.tar.gz manifest.txt)

for file in "${files[@]}" SHA256SUMS; do
  if [[ ! -f "${backup_dir}/${file}" || ! -s "${backup_dir}/${file}" ]]; then
    echo "Missing or empty backup file: ${file}" >&2
    exit 1
  fi
done

if command -v sha256sum >/dev/null 2>&1; then
  hash_command=(sha256sum)
elif command -v shasum >/dev/null 2>&1; then
  hash_command=(shasum -a 256)
else
  echo "Cannot verify backup: sha256sum or shasum is required." >&2
  exit 1
fi

# Recompute the complete set. Checking only the paths named in SHA256SUMS
# would also accept a truncated checksum file that omitted a payload.
sorted_checksums() {
  # sha256sum can mark binary files with "*" on Windows and a space on Linux.
  sed -E 's/^([[:xdigit:]]{64}) \*/\1  /; s/\r$//' | LC_ALL=C sort
}
actual="$(cd -- "${backup_dir}" && "${hash_command[@]}" "${files[@]}" | sorted_checksums)"
expected="$(sorted_checksums < "${backup_dir}/SHA256SUMS")"
if [[ "${actual}" != "${expected}" ]]; then
  echo "Backup checksums do not match the complete set of backup files." >&2
  exit 1
fi

echo "Reading PostgreSQL dump and validating media archive..."
docker compose run --rm -T --no-deps --entrypoint sh db -ec \
  'pg_restore --format=custom --exit-on-error --file=/dev/null' < "${backup_dir}/postgres.dump"
docker compose run --rm -T --no-deps --entrypoint python web \
  -c "$(<"${script_dir}/backup_media.py")" verify < "${backup_dir}/media.tar.gz"
