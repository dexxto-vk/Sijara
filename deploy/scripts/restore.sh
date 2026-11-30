#!/usr/bin/env sh
# SIJARA Verified Encrypted Restore Script (v0.8.1 — AES-256-GCM / SIJARA_BKP_V1)
# - Enforces isolated staging restore by default (NEVER overwrites PRODUCTION automatically)
# - Verifies external manifest, encrypted SHA-256, AES-GCM tag, and inner SHA-256 checksums
# - Restores PostgreSQL + PRIVATE_STORAGE_ROOT consistently
# - Runs automated DeletionManifest reconciliation & Django system checks
# - Blocks immediately on ANY integrity, decryption, or verification failure
# - Removes ALL decrypted plaintext temporary files on exit or error
set -eu

PACKAGE_PATH="${1:?Penggunaan: restore.sh <file.sijara.bkp.enc> <file.manifest.json> [--external-deletion-manifest <path>] [--allow-production-override]}"
MANIFEST_PATH="${2:?Penggunaan: restore.sh <file.sijara.bkp.enc> <file.manifest.json> [--external-deletion-manifest <path>] [--allow-production-override]}"
shift 2

EXT_DEL_MANIFEST=""
ALLOW_PROD_OVERRIDE="0"
while [ "$#" -gt 0 ]; do
    case "$1" in
        --external-deletion-manifest)
            EXT_DEL_MANIFEST="${2:?Path manifest penghapusan eksternal wajib diisi}"
            shift 2
            ;;
        --allow-production-override)
            ALLOW_PROD_OVERRIDE="1"
            shift 1
            ;;
        *)
            echo "[RESTORE] ERROR: Argumen tidak dikenal: $1" >&2
            exit 1
            ;;
    esac
done

PRIVATE_DIR="${PRIVATE_STORAGE_ROOT:-/data/private_storage}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
ENV_NAME="${SIJARA_ENVIRONMENT:-STAGING}"

: "${DATABASE_URL:?DATABASE_URL wajib diisi}"
: "${BACKUP_ENCRYPTION_KEY:?BACKUP_ENCRYPTION_KEY wajib diisi}"

if [ "${ENV_NAME}" = "PRODUCTION" ] && [ "${ALLOW_PROD_OVERRIDE}" != "1" ]; then
    echo "[RESTORE] BLOCKED: Restorasi langsung ke PRODUCTION dilarang secara default." >&2
    echo "[RESTORE] Lakukan restorasi dan verifikasi pada lingkungan STAGING terisolasi terlebih dahulu." >&2
    exit 2
fi

WORK_TMP="$(mktemp -d "${TMPDIR:-/tmp}/.sijara_restore_tmp_XXXXXX")"
cleanup() {
    rm -rf "${WORK_TMP}"
}
trap cleanup EXIT INT TERM

echo "[RESTORE] Verifying SHA-256 + AES-256-GCM integrity and decrypting ${PACKAGE_PATH}..."
"${PYTHON_BIN}" -m apps.retention.backup_crypto decrypt \
    --package "${PACKAGE_PATH}" \
    --manifest "${MANIFEST_PATH}" \
    --extract-dir "${WORK_TMP}"

echo "[RESTORE] Restoring PostgreSQL database into target (${ENV_NAME})..."
pg_restore --clean --if-exists --no-owner --no-privileges \
    --dbname="${DATABASE_URL}" \
    "${WORK_TMP}/database.dump"

echo "[RESTORE] Restoring PRIVATE_STORAGE_ROOT (${PRIVATE_DIR})..."
mkdir -p "${PRIVATE_DIR}"
tar -xzf "${WORK_TMP}/private_storage.tar.gz" -C "${PRIVATE_DIR}"

echo "[RESTORE] Running automated DeletionManifest reconciliation..."
if [ -n "${EXT_DEL_MANIFEST}" ]; then
    "${PYTHON_BIN}" -m django reconcile_deletions --manifest-file "${EXT_DEL_MANIFEST}" --apply
else
    "${PYTHON_BIN}" -m django reconcile_deletions --apply
fi

echo "[RESTORE] Running Django system check..."
"${PYTHON_BIN}" -m django check

echo "[RESTORE] Verified restore completed cleanly in ${ENV_NAME}. Plaintext temp files removed."
