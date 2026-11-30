#!/usr/bin/env sh
# SIJARA Consistent Backup Script (PostgreSQL + PRIVATE_STORAGE_ROOT)
# NEVER bundles .env or encryption keys (NIK_ENCRYPTION_KEY, ARCHIVE_ENCRYPTION_KEY, MFA_ENCRYPTION_KEY).
set -eu

BACKUP_DIR="${1:-./backups}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
TARGET_DIR="${BACKUP_DIR}/sijara_backup_${TIMESTAMP}"
PRIVATE_DIR="${PRIVATE_STORAGE_ROOT:-/data/private_storage}"

mkdir -p "${TARGET_DIR}"

echo "[BACKUP] Dumping PostgreSQL database..."
pg_dump --format=custom --no-owner --no-privileges "${DATABASE_URL:?DATABASE_URL wajib diisi}" \
    -f "${TARGET_DIR}/database.dump"

echo "[BACKUP] Archiving PRIVATE_STORAGE_ROOT (${PRIVATE_DIR})..."
if [ -d "${PRIVATE_DIR}" ]; then
    tar -czf "${TARGET_DIR}/private_storage.tar.gz" -C "${PRIVATE_DIR}" .
else
    mkdir -p "${PRIVATE_DIR}"
    tar -czf "${TARGET_DIR}/private_storage.tar.gz" -C "${PRIVATE_DIR}" .
fi

echo "[BACKUP] Generating SHA-256 checksums..."
(cd "${TARGET_DIR}" && sha256sum database.dump private_storage.tar.gz > SHA256SUMS.txt)

echo "[BACKUP] Completed: ${TARGET_DIR}"
echo "[BACKUP] REMINDER: Encryption keys are intentionally excluded. Store keys separately in a secret manager."
