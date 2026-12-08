#!/usr/bin/env sh
# SIJARA Encrypted Consistent Backup Script (AES-256-GCM / SIJARA_BKP_V1)
# - Covers PostgreSQL + PRIVATE_STORAGE_ROOT + ARCHIVE_ROOT consistently
# - Validates cryptographic key contract via config.settings.crypto_keys BEFORE any dump
# - Encrypts with BACKUP_ENCRYPTION_KEY (independent in staging/production) before writing final archive
# - Produces non-sensitive external JSON manifest with SHA-256 checksums
# - NEVER bundles .env or encryption keys (NIK, ARCHIVE, MFA, BACKUP, LEDGER, MASTER)
# - Cleans up ALL plaintext temporary files on exit or error (zero retained plaintext)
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
cleanup() {
    rm -rf "${WORK_TMP}"
}
trap cleanup EXIT INT TERM

OUT_PACKAGE="${BACKUP_DIR}/sijara_backup_${TIMESTAMP}.sijara.bkp.enc"
OUT_MANIFEST="${BACKUP_DIR}/sijara_backup_${TIMESTAMP}.manifest.json"

echo "[BACKUP] Dumping PostgreSQL database into isolated temporary workspace..."
pg_dump --format=custom --no-owner --no-privileges "${DATABASE_URL}" \
    -f "${WORK_TMP}/database.dump"

echo "[BACKUP] Exporting consistent ArchiveRecord inventory from PostgreSQL (fail-closed)..."
psql "${DATABASE_URL}" -v ON_ERROR_STOP=1 -At -c \
    "SELECT COALESCE(json_agg(json_build_object('archive_code', archive_code, 'stored_relative_path', stored_relative_path, 'encrypted_sha256', encrypted_sha256)), '[]'::json) FROM retention_archiverecord WHERE stored_relative_path <> '';" \
    > "${WORK_TMP}/archive_inventory.json"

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

echo "[BACKUP] Verifying encrypted backup package integrity (SHA-256 + AES-GCM tag)..."
"${PYTHON_BIN}" -m apps.retention.backup_crypto verify \
    --package "${OUT_PACKAGE}" \
    --manifest "${OUT_MANIFEST}"

echo "[BACKUP] Completed encrypted backup:"
echo "  Package : ${OUT_PACKAGE}"
echo "  Manifest: ${OUT_MANIFEST}"
echo "[BACKUP] Plaintext temporary workspace will be removed automatically."
echo "[BACKUP] REMINDER: All encryption keys are intentionally excluded. Store keys separately in a secret manager."
