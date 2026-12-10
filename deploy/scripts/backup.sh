#!/usr/bin/env sh
# SIJARA Encrypted Consistent Backup Script (AES-256-GCM / SIJARA_BKP_V1)
# - Captures PostgreSQL pg_dump AND ArchiveRecord inventory from ONE consistent MVCC snapshot
#   (REPEATABLE READ READ ONLY + pg_export_snapshot() + pg_dump --snapshot)
# - Validates PostgreSQL custom dump archive via pg_restore --list before packaging
# - Covers PostgreSQL + PRIVATE_STORAGE_ROOT + ARCHIVE_ROOT consistently with archive SHA-256 validation
# - Validates cryptographic key contract via config.settings.crypto_keys BEFORE any dump
# - Encrypts with BACKUP_ENCRYPTION_KEY (independent in staging/production) before writing final archive
# - Verifies final encrypted backup package (SHA-256, AES-256-GCM tag, inner checksums, archive inventory)
# - Produces non-sensitive external JSON manifest with SHA-256 checksums
# - NEVER bundles .env or encryption keys (NIK, ARCHIVE, MFA, BACKUP, LEDGER, MASTER)
# - Cleans up ALL plaintext temporary files on exit or error and removes unverified outputs on failure
set -eu

BACKUP_DIR="${1:-./backups}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
PRIVATE_DIR="${PRIVATE_STORAGE_ROOT:-/data/private_storage}"
ARCHIVE_DIR="${ARCHIVE_ROOT:-}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
ENV_NAME="${SIJARA_ENVIRONMENT:-LOCAL}"

: "${DATABASE_URL:?DATABASE_URL wajib diisi}"

# Fail-closed validation of operational key contract (supports explicit BACKUP_ENCRYPTION_KEY
# and non-production / migration HKDF derivation via SIJARA_MASTER_KEY; NEVER prints secrets).
"${PYTHON_BIN}" -m config.settings.crypto_keys check-backup --environment "${ENV_NAME}"

mkdir -p "${BACKUP_DIR}"
WORK_TMP="$(mktemp -d "${BACKUP_DIR}/.sijara_bkp_tmp_XXXXXX")"
OUT_PACKAGE="${BACKUP_DIR}/sijara_backup_${TIMESTAMP}.sijara.bkp.enc"
OUT_MANIFEST="${BACKUP_DIR}/sijara_backup_${TIMESTAMP}.manifest.json"
BACKUP_COMPLETED="0"

cleanup() {
    rm -rf "${WORK_TMP}"
    if [ "${BACKUP_COMPLETED}" != "1" ]; then
        rm -f "${OUT_PACKAGE}" "${OUT_MANIFEST}"
    fi
}
trap cleanup EXIT INT TERM

echo "[BACKUP] Capturing consistent PostgreSQL snapshot (REPEATABLE READ READ ONLY + pg_export_snapshot) for pg_dump & ArchiveRecord inventory..."
"${PYTHON_BIN}" -m apps.retention.backup_crypto snapshot-dump \
    --out-dump "${WORK_TMP}/database.dump" \
    --out-inventory "${WORK_TMP}/archive_inventory.json"

if [ -n "${ARCHIVE_DIR}" ]; then
    echo "[BACKUP] Encrypting database.dump + PRIVATE_STORAGE_ROOT (${PRIVATE_DIR}) + ARCHIVE_ROOT (${ARCHIVE_DIR}) with AES-256-GCM (SIJARA_BKP_V1)..."
    "${PYTHON_BIN}" -m apps.retention.backup_crypto encrypt \
        --db-dump "${WORK_TMP}/database.dump" \
        --private-dir "${PRIVATE_DIR}" \
        --archive-dir "${ARCHIVE_DIR}" \
        --archive-inventory "${WORK_TMP}/archive_inventory.json" \
        --out-package "${OUT_PACKAGE}" \
        --out-manifest "${OUT_MANIFEST}" \
        --environment "${ENV_NAME}"
else
    echo "[BACKUP] Encrypting database.dump + PRIVATE_STORAGE_ROOT (${PRIVATE_DIR}) with AES-256-GCM (SIJARA_BKP_V1)..."
    "${PYTHON_BIN}" -m apps.retention.backup_crypto encrypt \
        --db-dump "${WORK_TMP}/database.dump" \
        --private-dir "${PRIVATE_DIR}" \
        --archive-inventory "${WORK_TMP}/archive_inventory.json" \
        --out-package "${OUT_PACKAGE}" \
        --out-manifest "${OUT_MANIFEST}" \
        --environment "${ENV_NAME}"
fi

echo "[BACKUP] Verifying encrypted backup package integrity (SHA-256 + AES-GCM tag + archive validation)..."
"${PYTHON_BIN}" -m apps.retention.backup_crypto verify \
    --package "${OUT_PACKAGE}" \
    --manifest "${OUT_MANIFEST}"

BACKUP_COMPLETED="1"

echo "[BACKUP] Completed encrypted backup:"
echo "  Package : ${OUT_PACKAGE}"
echo "  Manifest: ${OUT_MANIFEST}"
echo "[BACKUP] Plaintext temporary workspace will be removed automatically."
echo "[BACKUP] REMINDER: All encryption keys are intentionally excluded. Store keys separately in a secret manager."
