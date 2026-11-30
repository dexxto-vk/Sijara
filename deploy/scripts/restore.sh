#!/usr/bin/env sh
# SIJARA Controlled Restore Script (PostgreSQL + PRIVATE_STORAGE_ROOT)
# Verifies SHA-256 checksums before restoring and reminds operator to run DeletionManifest reconciliation.
set -eu

SOURCE_DIR="${1:?Penggunaan: restore.sh <direktori_backup>}"
PRIVATE_DIR="${PRIVATE_STORAGE_ROOT:-/data/private_storage}"

if [ ! -f "${SOURCE_DIR}/SHA256SUMS.txt" ]; then
    echo "[RESTORE] ERROR: SHA256SUMS.txt tidak ditemukan di ${SOURCE_DIR}" >&2
    exit 1
fi

echo "[RESTORE] Verifying SHA-256 checksums..."
(cd "${SOURCE_DIR}" && sha256sum -c SHA256SUMS.txt)

echo "[RESTORE] Restoring PostgreSQL database..."
pg_restore --clean --if-exists --no-owner --no-privileges \
    --dbname="${DATABASE_URL:?DATABASE_URL wajib diisi}" \
    "${SOURCE_DIR}/database.dump"

echo "[RESTORE] Restoring PRIVATE_STORAGE_ROOT (${PRIVATE_DIR})..."
mkdir -p "${PRIVATE_DIR}"
tar -xzf "${SOURCE_DIR}/private_storage.tar.gz" -C "${PRIVATE_DIR}"

echo "[RESTORE] Completed successfully."
echo "[RESTORE] MANDATORY POST-RESTORE STEPS:"
echo "  1. Verify NIK_ENCRYPTION_KEY, ARCHIVE_ENCRYPTION_KEY, and MFA_ENCRYPTION_KEY from your secret manager."
echo "  2. Run DeletionManifest reconciliation if restoring from a snapshot older than the latest purge."
echo "  3. Verify encrypted archive SHA-256 + AES-GCM integrity before reopening traffic."
