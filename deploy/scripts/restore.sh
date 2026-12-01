#!/usr/bin/env sh
# SIJARA Fail-Closed Verified Encrypted Restore Script (v0.8.2 — AES-256-GCM / SIJARA_BKP_V1)
# - NEVER defaults missing SIJARA_ENVIRONMENT (fail-closed)
# - Case-insensitive normalization supporting ONLY: LOCAL, SIMULATION, TEST, STAGING, PRODUCTION
# - Verifies target database host & name and displays them before execution
# - Requires explicit --confirm-destructive-restore for ANY destructive restore
# - Denies PRODUCTION by default; requires separately controlled signed approval file + override flag
# - Verifies encrypted backup (SHA-256 + AES-256-GCM) AND external deletion ledger + checkpoint
# - Removes ALL plaintext temporary files on exit or error
set -eu

if [ "$#" -lt 2 ]; then
    echo "Penggunaan: restore.sh <file.sijara.bkp.enc> <file.manifest.json> --confirm-destructive-restore [--ledger-path <path>] [--checkpoint-path <path>] [--expected-db-name <name>] [--expected-db-host <host>] [--allow-missing-ledger] [--allow-production-override --production-approval-file <path>]" >&2
    exit 1
fi

PACKAGE_PATH="$1"
MANIFEST_PATH="$2"
shift 2

LEDGER_PATH=""
CHECKPOINT_PATH=""
EXPECTED_DB_NAME=""
EXPECTED_DB_HOST=""
CONFIRM_DESTRUCTIVE="0"
ALLOW_MISSING_LEDGER="0"
ALLOW_PROD_OVERRIDE="0"
PROD_APPROVAL_FILE=""

while [ "$#" -gt 0 ]; do
    case "$1" in
        --ledger-path)
            LEDGER_PATH="${2:?Path deletion ledger eksternal wajib diisi}"
            shift 2
            ;;
        --checkpoint-path)
            CHECKPOINT_PATH="${2:?Path checkpoint independen wajib diisi}"
            shift 2
            ;;
        --expected-db-name)
            EXPECTED_DB_NAME="${2:?Nama database target wajib diisi}"
            shift 2
            ;;
        --expected-db-host)
            EXPECTED_DB_HOST="${2:?Host database target wajib diisi}"
            shift 2
            ;;
        --confirm-destructive-restore)
            CONFIRM_DESTRUCTIVE="1"
            shift 1
            ;;
        --allow-missing-ledger)
            ALLOW_MISSING_LEDGER="1"
            shift 1
            ;;
        --allow-production-override)
            ALLOW_PROD_OVERRIDE="1"
            shift 1
            ;;
        --production-approval-file)
            PROD_APPROVAL_FILE="${2:?Path berkas persetujuan produksi wajib diisi}"
            shift 2
            ;;
        *)
            echo "[RESTORE] ERROR: Argumen tidak dikenal: $1" >&2
            exit 1
            ;;
    esac
done

PYTHON_BIN="${PYTHON_BIN:-python3}"
PRIVATE_DIR="${PRIVATE_STORAGE_ROOT:-/data/private_storage}"

# 1. Fail-closed explicit SIJARA_ENVIRONMENT validation (NO implicit default!)
RAW_ENV="${SIJARA_ENVIRONMENT:-}"
if [ -z "${RAW_ENV}" ]; then
    echo "[RESTORE] BLOCKED (fail-closed): SIJARA_ENVIRONMENT wajib diisi secara eksplisit (tidak boleh kosong atau default)." >&2
    exit 2
fi

ENV_NAME="$(printf '%s' "${RAW_ENV}" | tr '[:lower:]' '[:upper:]' | tr -d '[:space:]')"
case "${ENV_NAME}" in
    LOCAL|SIMULATION|TEST|STAGING|PRODUCTION)
        ;;
    *)
        echo "[RESTORE] BLOCKED (fail-closed): SIJARA_ENVIRONMENT='${RAW_ENV}' tidak dikenal. Hanya menerima: LOCAL, SIMULATION, TEST, STAGING, PRODUCTION." >&2
        exit 2
        ;;
esac

if [ -z "${DATABASE_URL:-}" ]; then
    echo "[RESTORE] BLOCKED (fail-closed): DATABASE_URL wajib diisi." >&2
    exit 2
fi
if [ -z "${BACKUP_ENCRYPTION_KEY:-}" ]; then
    echo "[RESTORE] BLOCKED (fail-closed): BACKUP_ENCRYPTION_KEY wajib diisi." >&2
    exit 2
fi

# 2. Extract and verify target database identity (host & name) via Python URL parser
DB_IDENTITY="$("${PYTHON_BIN}" -c "import os, urllib.parse as u; p=u.urlparse(os.environ['DATABASE_URL']); print((p.hostname or '') + '|' + p.path.lstrip('/'))")"
TARGET_DB_HOST="$(printf '%s' "${DB_IDENTITY}" | cut -d'|' -f1)"
TARGET_DB_NAME="$(printf '%s' "${DB_IDENTITY}" | cut -d'|' -f2)"

if [ -z "${TARGET_DB_NAME}" ]; then
    echo "[RESTORE] BLOCKED (fail-closed): Nama database target pada DATABASE_URL tidak valid." >&2
    exit 2
fi

if [ -n "${EXPECTED_DB_NAME}" ] && [ "${TARGET_DB_NAME}" != "${EXPECTED_DB_NAME}" ]; then
    echo "[RESTORE] BLOCKED (fail-closed): Database target '${TARGET_DB_NAME}' tidak cocok dengan --expected-db-name '${EXPECTED_DB_NAME}'." >&2
    exit 2
fi
if [ -n "${EXPECTED_DB_HOST}" ] && [ "${TARGET_DB_HOST}" != "${EXPECTED_DB_HOST}" ]; then
    echo "[RESTORE] BLOCKED (fail-closed): Host database target '${TARGET_DB_HOST}' tidak cocok dengan --expected-db-host '${EXPECTED_DB_HOST}'." >&2
    exit 2
fi

echo "[RESTORE] Target Environment : ${ENV_NAME}"
echo "[RESTORE] Target Database    : ${TARGET_DB_NAME} (host: ${TARGET_DB_HOST:-local})"

# 3. Require explicit confirmation for ANY destructive restore
if [ "${CONFIRM_DESTRUCTIVE}" != "1" ]; then
    echo "[RESTORE] BLOCKED (fail-closed): Operasi restore bersifat destruktif dan wajib menyertakan --confirm-destructive-restore." >&2
    exit 2
fi

# 4. Strict Production Restore Guard (NEVER relies on CLI flag alone; requires signed approval record)
if [ "${ENV_NAME}" = "PRODUCTION" ]; then
    if [ "${ALLOW_PROD_OVERRIDE}" != "1" ] || [ -z "${PROD_APPROVAL_FILE}" ] || [ ! -f "${PROD_APPROVAL_FILE}" ]; then
        echo "[RESTORE] BLOCKED (fail-closed): Restorasi PRODUCTION ditolak secara default." >&2
        echo "[RESTORE] Diperlukan verifikasi STAGING terlebih dahulu, --allow-production-override, dan --production-approval-file terotorisasi." >&2
        exit 2
    fi
    "${PYTHON_BIN}" - "${PROD_APPROVAL_FILE}" "${TARGET_DB_NAME}" "${TARGET_DB_HOST}" << 'PYEOF'
import datetime, hashlib, hmac, json, os, sys
from pathlib import Path

approval_path = Path(sys.argv[1])
target_db = sys.argv[2]
target_host = sys.argv[3]
key = os.environ.get("DELETION_LEDGER_HMAC_KEY", "").strip()
if not key:
    print("[RESTORE] BLOCKED: DELETION_LEDGER_HMAC_KEY wajib tersedia untuk memverifikasi approval produksi.", file=sys.stderr)
    sys.exit(2)

data = json.loads(approval_path.read_text(encoding="utf-8"))
required = {"approval_id", "approved_by", "ticket_ref", "target_environment", "target_db_name", "target_db_host", "expires_at_utc", "approval_hmac"}
if not required.issubset(data.keys()):
    print("[RESTORE] BLOCKED: Berkas persetujuan produksi tidak lengkap.", file=sys.stderr)
    sys.exit(2)
if str(data["target_environment"]).upper() != "PRODUCTION" or data["target_db_name"] != target_db or data["target_db_host"] != target_host:
    print("[RESTORE] BLOCKED: Berkas persetujuan produksi tidak cocok dengan target database/lingkungan.", file=sys.stderr)
    sys.exit(2)
exp = datetime.datetime.fromisoformat(str(data["expires_at_utc"]).replace("Z", "+00:00"))
if exp <= datetime.datetime.now(datetime.UTC):
    print("[RESTORE] BLOCKED: Berkas persetujuan produksi telah kedaluwarsa.", file=sys.stderr)
    sys.exit(2)
body = {k: data[k] for k in sorted(required - {"approval_hmac"})}
expected = hmac.new(key.encode("utf-8"), json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8"), hashlib.sha256).hexdigest()
if not hmac.compare_digest(expected, str(data["approval_hmac"])):
    print("[RESTORE] BLOCKED: Tanda tangan HMAC persetujuan produksi tidak valid.", file=sys.stderr)
    sys.exit(2)
print(f"[RESTORE] Production approval verified: {data['approval_id']} (ticket={data['ticket_ref']}, by={data['approved_by']})")
PYEOF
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

SNAPSHOT_TS="$("${PYTHON_BIN}" -c "import json, sys; print(json.load(open(sys.argv[1], encoding='utf-8')).get('created_at_utc', ''))" "${MANIFEST_PATH}")"

echo "[RESTORE] Restoring PostgreSQL database into ${TARGET_DB_NAME} (${ENV_NAME})..."
pg_restore --clean --if-exists --no-owner --no-privileges \
    --dbname="${DATABASE_URL}" \
    "${WORK_TMP}/database.dump"

echo "[RESTORE] Restoring PRIVATE_STORAGE_ROOT (${PRIVATE_DIR})..."
mkdir -p "${PRIVATE_DIR}"
tar -xzf "${WORK_TMP}/private_storage.tar.gz" -C "${PRIVATE_DIR}"

echo "[RESTORE] Running fail-closed external Deletion Ledger & Manifest reconciliation..."
RECON_ARGS="--apply"
if [ -n "${LEDGER_PATH}" ]; then
    RECON_ARGS="${RECON_ARGS} --ledger-path ${LEDGER_PATH}"
fi
if [ -n "${CHECKPOINT_PATH}" ]; then
    RECON_ARGS="${RECON_ARGS} --checkpoint-path ${CHECKPOINT_PATH}"
fi
if [ -n "${SNAPSHOT_TS}" ]; then
    RECON_ARGS="${RECON_ARGS} --snapshot-timestamp ${SNAPSHOT_TS}"
fi
if [ "${ALLOW_MISSING_LEDGER}" = "1" ]; then
    RECON_ARGS="${RECON_ARGS} --allow-missing-ledger"
fi

# shellcheck disable=SC2086
"${PYTHON_BIN}" -m django reconcile_deletions ${RECON_ARGS}

echo "[RESTORE] Running Django system check..."
"${PYTHON_BIN}" -m django check

echo "[RESTORE] Verified restore completed cleanly in ${ENV_NAME} (${TARGET_DB_NAME}). Plaintext temp files removed."
