#!/usr/bin/env sh
# SIJARA Fail-Closed Pre-Verified Isolated Restore Script (v0.8.3 — AES-256-GCM / SIJARA_BKP_V1)
# Safety guarantees:
# - NEVER defaults missing SIJARA_ENVIRONMENT (fail-closed)
# - Verifies target DB identity, authorization, encrypted package integrity, AND external deletion ledger
#   + independent checkpoint BEFORE writing anything to target DB or target PRIVATE_STORAGE_ROOT
# - Runs restoration, deletion reconciliation, and DB-attachment SHA-256 verification inside an
#   ISOLATED staging database and isolated staging private_storage directory BEFORE promoting to target
# - Rejects ledger/checkpoint paths residing inside PRIVATE_STORAGE_ROOT (unless --allow-legacy-ledger-path)
# - Removes ALL plaintext temporary files and temporary staging DB on exit or error
set -eu

if [ "$#" -lt 2 ]; then
    echo "Penggunaan: restore.sh <file.sijara.bkp.enc> <file.manifest.json> --confirm-destructive-restore [--ledger-path <path>] [--checkpoint-path <path>] [--expected-db-name <name>] [--expected-db-host <host>] [--staging-database-url <url>] [--allow-missing-ledger] [--allow-legacy-ledger-path] [--allow-production-override --production-approval-file <path>]" >&2
    exit 1
fi

PACKAGE_PATH="$1"
MANIFEST_PATH="$2"
shift 2

LEDGER_PATH=""
CHECKPOINT_PATH=""
EXPECTED_DB_NAME=""
EXPECTED_DB_HOST=""
STAGING_DATABASE_URL=""
CONFIRM_DESTRUCTIVE="0"
ALLOW_MISSING_LEDGER="0"
ALLOW_LEGACY_LEDGER="0"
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
        --staging-database-url)
            STAGING_DATABASE_URL="${2:?URL database staging terisolasi wajib diisi}"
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
        --allow-legacy-ledger-path)
            ALLOW_LEGACY_LEDGER="1"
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
PRIVATE_DIR="${PRIVATE_DIR%/}"
if [ -z "${PRIVATE_DIR}" ]; then
    echo "[RESTORE] BLOCKED (fail-closed): PRIVATE_STORAGE_ROOT tidak valid (kosong atau root '/')." >&2
    exit 2
fi
ARCHIVE_DIR="${ARCHIVE_ROOT:-}"
if [ -n "${ARCHIVE_DIR}" ]; then
    ARCHIVE_DIR="${ARCHIVE_DIR%/}"
    if [ -z "${ARCHIVE_DIR}" ]; then
        echo "[RESTORE] BLOCKED (fail-closed): ARCHIVE_ROOT tidak valid (root '/')." >&2
        exit 2
    fi
fi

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

# 2. Extract and verify target database identity (host & name)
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

# 4. Strict Production Restore Guard (NEVER relies on CLI flag alone; requires HMAC-signed approval record)
if [ "${ENV_NAME}" = "PRODUCTION" ]; then
    if [ "${ALLOW_PROD_OVERRIDE}" != "1" ] || [ -z "${PROD_APPROVAL_FILE}" ] || [ ! -f "${PROD_APPROVAL_FILE}" ]; then
        echo "[RESTORE] BLOCKED (fail-closed): Restorasi PRODUCTION ditolak secara default." >&2
        echo "[RESTORE] Diperlukan verifikasi STAGING terlebih dahulu, --allow-production-override, dan --production-approval-file terotorisasi." >&2
        exit 2
    fi
    "${PYTHON_BIN}" - "${PROD_APPROVAL_FILE}" "${TARGET_DB_NAME}" "${TARGET_DB_HOST}" << 'PYEOF'
import datetime, hashlib, hmac, json, os, sys
from pathlib import Path
from config.settings.crypto_keys import ImproperlyConfigured, resolve_ops_key

approval_path = Path(sys.argv[1])
target_db = sys.argv[2]
target_host = sys.argv[3]
try:
    key = resolve_ops_key(os.environ, "DELETION_LEDGER_HMAC_KEY", environment="PRODUCTION")
except ImproperlyConfigured as exc:
    print(f"[RESTORE] BLOCKED: {exc}", file=sys.stderr)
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

# 4b. Validate operational key contract consistently with Django & backup_crypto (fail-closed, never prints secrets)
"${PYTHON_BIN}" -m config.settings.crypto_keys check-restore --environment "${ENV_NAME}"

# 5. Ensure ledger & checkpoint are OUTSIDE PRIVATE_STORAGE_ROOT (unless --allow-legacy-ledger-path)
if [ "${ALLOW_LEGACY_LEDGER}" != "1" ]; then
    "${PYTHON_BIN}" - "${PRIVATE_DIR}" "${LEDGER_PATH}" "${CHECKPOINT_PATH}" << 'PYEOF'
import os, sys
from pathlib import Path

priv = Path(sys.argv[1]).resolve()
lpath = Path(sys.argv[2] or os.environ.get("DELETION_LEDGER_PATH", "")).resolve() if (sys.argv[2] or os.environ.get("DELETION_LEDGER_PATH", "")) else None
cpath = Path(sys.argv[3] or os.environ.get("DELETION_LEDGER_CHECKPOINT_PATH", "")).resolve() if (sys.argv[3] or os.environ.get("DELETION_LEDGER_CHECKPOINT_PATH", "")) else None

for label, cand in (("DELETION_LEDGER_PATH", lpath), ("DELETION_LEDGER_CHECKPOINT_PATH", cpath)):
    if cand is None:
        continue
    try:
        cand.relative_to(priv)
        print(f"[RESTORE] BLOCKED (fail-closed): {label} ({cand}) berada di dalam PRIVATE_STORAGE_ROOT ({priv}). Pindahkan ledger ke luar cakupan backup/restore.", file=sys.stderr)
        sys.exit(2)
    except ValueError:
        pass
PYEOF
fi

# Build common reconcile_deletions flags safely
set --
if [ -n "${LEDGER_PATH}" ]; then
    set -- "$@" --ledger-path "${LEDGER_PATH}"
fi
if [ -n "${CHECKPOINT_PATH}" ]; then
    set -- "$@" --checkpoint-path "${CHECKPOINT_PATH}"
fi
if [ "${ALLOW_MISSING_LEDGER}" = "1" ]; then
    set -- "$@" --allow-missing-ledger
fi

# 6. PHASE 1 (ZERO TARGET MUTATION): Verify external Deletion Ledger & Independent Checkpoint BEFORE touching target!
echo "[RESTORE] Phase 1: Verifying external Deletion Ledger & Independent Checkpoint BEFORE touching target..."
"${PYTHON_BIN}" -m django reconcile_deletions --verify-only "$@"

WORK_TMP="$(mktemp -d "${TMPDIR:-/tmp}/.sijara_restore_tmp_XXXXXX")"
CREATED_STAGING_DB=""
ADMIN_DB_URL=""
PRE_PROMOTE_DB_DUMP="${WORK_TMP}/pre_promote_target.dump"
PREV_PRIVATE_BAK="${PRIVATE_DIR}.prev_bak_$$"
PREV_ARCHIVE_BAK=""
if [ -n "${ARCHIVE_DIR}" ]; then
    PREV_ARCHIVE_BAK="${ARCHIVE_DIR}.prev_bak_$$"
fi
PROMOTION_IN_PROGRESS="0"
ROLLBACK_DONE="0"
RETAIN_PRE_PROMOTE_BACKUP="0"
PRIVATE_EXISTED_BEFORE="0"
PRIVATE_MOVED_TO_BAK="0"
PRIVATE_PROMOTION_ATTEMPTED="0"
PRIVATE_PROMOTED="0"
ARCHIVE_EXISTED_BEFORE="0"
ARCHIVE_MOVED_TO_BAK="0"
ARCHIVE_PROMOTION_ATTEMPTED="0"
ARCHIVE_PROMOTED="0"
DB_PROMOTION_STARTED="0"

rollback_promotion() {
    ROLLBACK_DONE="1"
    ROLLBACK_ERR=0
    echo "[RESTORE] ROLLBACK: Memulihkan database target dan direktori penyimpanan ke kondisi pra-promosi..." >&2

    # 1. Rollback PRIVATE_STORAGE_ROOT (both pre-existing and originally-absent cases)
    if [ "${PRIVATE_MOVED_TO_BAK}" = "1" ]; then
        if [ -e "${PRIVATE_DIR}" ]; then
            if ! rm -rf "${PRIVATE_DIR}"; then
                echo "[RESTORE] CRITICAL ROLLBACK ERROR: Gagal menghapus PRIVATE_STORAGE_ROOT baru (${PRIVATE_DIR}); mempertahankan backup di ${PREV_PRIVATE_BAK}" >&2
                ROLLBACK_ERR=1
            fi
        fi
        if [ ! -e "${PRIVATE_DIR}" ]; then
            if [ -e "${PREV_PRIVATE_BAK}" ]; then
                if mv "${PREV_PRIVATE_BAK}" "${PRIVATE_DIR}"; then
                    PRIVATE_MOVED_TO_BAK="0"
                    PRIVATE_PROMOTED="0"
                else
                    echo "[RESTORE] CRITICAL ROLLBACK ERROR: Gagal memulihkan PRIVATE_STORAGE_ROOT dari ${PREV_PRIVATE_BAK}" >&2
                    ROLLBACK_ERR=1
                fi
            else
                echo "[RESTORE] CRITICAL ROLLBACK ERROR: Backup PRIVATE_STORAGE_ROOT (${PREV_PRIVATE_BAK}) hilang saat rollback" >&2
                ROLLBACK_ERR=1
            fi
        fi
    elif [ "${PRIVATE_EXISTED_BEFORE}" = "0" ] && [ "${PRIVATE_PROMOTION_ATTEMPTED}" = "1" ]; then
        if [ -e "${PRIVATE_DIR}" ]; then
            if rm -rf "${PRIVATE_DIR}"; then
                PRIVATE_PROMOTED="0"
            else
                echo "[RESTORE] CRITICAL ROLLBACK ERROR: Gagal menghapus PRIVATE_STORAGE_ROOT baru (${PRIVATE_DIR}) yang awalnya tidak ada" >&2
                ROLLBACK_ERR=1
            fi
        fi
    fi

    # 2. Rollback ARCHIVE_ROOT (both pre-existing and originally-absent cases)
    if [ -n "${ARCHIVE_DIR}" ]; then
        if [ "${ARCHIVE_MOVED_TO_BAK}" = "1" ]; then
            if [ -e "${ARCHIVE_DIR}" ]; then
                if ! rm -rf "${ARCHIVE_DIR}"; then
                    echo "[RESTORE] CRITICAL ROLLBACK ERROR: Gagal menghapus ARCHIVE_ROOT baru (${ARCHIVE_DIR}); mempertahankan backup di ${PREV_ARCHIVE_BAK}" >&2
                    ROLLBACK_ERR=1
                fi
            fi
            if [ ! -e "${ARCHIVE_DIR}" ]; then
                if [ -e "${PREV_ARCHIVE_BAK}" ]; then
                    if mv "${PREV_ARCHIVE_BAK}" "${ARCHIVE_DIR}"; then
                        ARCHIVE_MOVED_TO_BAK="0"
                        ARCHIVE_PROMOTED="0"
                    else
                        echo "[RESTORE] CRITICAL ROLLBACK ERROR: Gagal memulihkan ARCHIVE_ROOT dari ${PREV_ARCHIVE_BAK}" >&2
                        ROLLBACK_ERR=1
                    fi
                else
                    echo "[RESTORE] CRITICAL ROLLBACK ERROR: Backup ARCHIVE_ROOT (${PREV_ARCHIVE_BAK}) hilang saat rollback" >&2
                    ROLLBACK_ERR=1
                fi
            fi
        elif [ "${ARCHIVE_EXISTED_BEFORE}" = "0" ] && [ "${ARCHIVE_PROMOTION_ATTEMPTED}" = "1" ]; then
            if [ -e "${ARCHIVE_DIR}" ]; then
                if rm -rf "${ARCHIVE_DIR}"; then
                    ARCHIVE_PROMOTED="0"
                else
                    echo "[RESTORE] CRITICAL ROLLBACK ERROR: Gagal menghapus ARCHIVE_ROOT baru (${ARCHIVE_DIR}) yang awalnya tidak ada" >&2
                    ROLLBACK_ERR=1
                fi
            fi
        fi
    fi

    # 3. Rollback target database if Phase 3c promotion started (reset public schema so newly promoted tables are dropped too)
    if [ "${DB_PROMOTION_STARTED}" = "1" ]; then
        if [ -s "${PRE_PROMOTE_DB_DUMP}" ]; then
            if ! psql "${DATABASE_URL}" -v ON_ERROR_STOP=1 -c "DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;" || \
               ! pg_restore --no-owner --no-privileges \
                --dbname="${DATABASE_URL}" "${PRE_PROMOTE_DB_DUMP}"; then
                echo "[RESTORE] CRITICAL ROLLBACK ERROR: Gagal memulihkan database target dari ${PRE_PROMOTE_DB_DUMP}" >&2
                ROLLBACK_ERR=1
            fi
        else
            echo "[RESTORE] CRITICAL ROLLBACK ERROR: pre_promote_target.dump tidak tersedia atau kosong." >&2
            ROLLBACK_ERR=1
        fi
    fi

    if [ "${ROLLBACK_ERR}" != "0" ]; then
        RETAIN_PRE_PROMOTE_BACKUP="1"
        echo "[RESTORE] CRITICAL: Rollback terpadu melaporkan kegagalan parsial; backup pra-promosi dipertahankan untuk intervensi operator segera!" >&2
    else
        PROMOTION_IN_PROGRESS="0"
    fi
    return "${ROLLBACK_ERR}"
}

cleanup() {
    if [ "${PROMOTION_IN_PROGRESS}" = "1" ] && [ "${ROLLBACK_DONE}" != "1" ]; then
        rollback_promotion || true
    fi
    if [ -n "${CREATED_STAGING_DB}" ] && [ -n "${ADMIN_DB_URL}" ]; then
        psql "${ADMIN_DB_URL}" -v ON_ERROR_STOP=0 -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '${CREATED_STAGING_DB}' AND pid <> pg_backend_pid();" >/dev/null 2>&1 || true
        psql "${ADMIN_DB_URL}" -v ON_ERROR_STOP=0 -c "DROP DATABASE IF EXISTS \"${CREATED_STAGING_DB}\";" >/dev/null 2>&1 || true
    fi
    if [ "${RETAIN_PRE_PROMOTE_BACKUP}" = "1" ]; then
        rm -rf "${WORK_TMP}/staged_private_storage" "${WORK_TMP}/staged_archives" \
            "${WORK_TMP}/database.dump" "${WORK_TMP}/verified_reconciled.dump" \
            "${WORK_TMP}/private_storage.tar.gz" "${WORK_TMP}/archives.tar.gz" >/dev/null 2>&1 || true
        if [ -f "${PRE_PROMOTE_DB_DUMP}" ]; then
            chmod 600 "${PRE_PROMOTE_DB_DUMP}" >/dev/null 2>&1 || true
            echo "[RESTORE] RETAINED BACKUP: pre_promote_target.dump dipertahankan di ${PRE_PROMOTE_DB_DUMP}" >&2
        fi
        if [ -e "${PREV_PRIVATE_BAK}" ]; then
            echo "[RESTORE] RETAINED BACKUP: backup PRIVATE_STORAGE_ROOT dipertahankan di ${PREV_PRIVATE_BAK}" >&2
        fi
        if [ -n "${PREV_ARCHIVE_BAK}" ] && [ -e "${PREV_ARCHIVE_BAK}" ]; then
            echo "[RESTORE] RETAINED BACKUP: backup ARCHIVE_ROOT dipertahankan di ${PREV_ARCHIVE_BAK}" >&2
        fi
    else
        rm -rf "${WORK_TMP}"
    fi
}
trap cleanup EXIT INT TERM

echo "[RESTORE] Phase 1b: Verifying SHA-256 + AES-256-GCM integrity and decrypting ${PACKAGE_PATH}..."
"${PYTHON_BIN}" -m apps.retention.backup_crypto decrypt \
    --package "${PACKAGE_PATH}" \
    --manifest "${MANIFEST_PATH}" \
    --extract-dir "${WORK_TMP}"

SNAPSHOT_TS="$("${PYTHON_BIN}" -c "import json, sys; print(json.load(open(sys.argv[1], encoding='utf-8')).get('created_at_utc', ''))" "${MANIFEST_PATH}")"

# 7. PHASE 2 (ISOLATED STAGING): Extract private storage (+ optional archives) & restore + reconcile + verify attachments in ISOLATION!
STAGED_PRIVATE_DIR="${WORK_TMP}/staged_private_storage"
STAGED_ARCHIVE_DIR="${WORK_TMP}/staged_archives"
echo "[RESTORE] Phase 2a: Extracting private storage into isolated staging directory..."
"${PYTHON_BIN}" -m apps.retention.backup_crypto extract-private \
    --tar "${WORK_TMP}/private_storage.tar.gz" \
    --dest "${STAGED_PRIVATE_DIR}"

HAS_STAGED_ARCHIVES="0"
if [ -f "${WORK_TMP}/archives.tar.gz" ]; then
    echo "[RESTORE] Phase 2a-archives: Extracting encrypted archive volume into isolated staging directory..."
    "${PYTHON_BIN}" -m apps.retention.backup_crypto extract-private \
        --tar "${WORK_TMP}/archives.tar.gz" \
        --dest "${STAGED_ARCHIVE_DIR}"
    HAS_STAGED_ARCHIVES="1"
fi

if [ -n "${STAGING_DATABASE_URL}" ]; then
    EFFECTIVE_STAGING_DB_URL="${STAGING_DATABASE_URL}"
    echo "[RESTORE] Phase 2b: Using caller-provided isolated staging database..."
else
    CREATED_STAGING_DB="sijara_stage_$$_$(date -u +%s)"
    URLS_PAIR="$("${PYTHON_BIN}" - "${DATABASE_URL}" "${CREATED_STAGING_DB}" << 'PYEOF'
import sys, urllib.parse as u
p = u.urlparse(sys.argv[1])
stage_db = sys.argv[2]
admin_url = u.urlunparse(p._replace(path="/postgres"))
stage_url = u.urlunparse(p._replace(path=f"/{stage_db}"))
print(admin_url + "|" + stage_url)
PYEOF
)"
    ADMIN_DB_URL="$(printf '%s' "${URLS_PAIR}" | cut -d'|' -f1)"
    EFFECTIVE_STAGING_DB_URL="$(printf '%s' "${URLS_PAIR}" | cut -d'|' -f2)"
    echo "[RESTORE] Phase 2b: Creating isolated staging database ${CREATED_STAGING_DB}..."
    if ! psql "${ADMIN_DB_URL}" -v ON_ERROR_STOP=1 -c "CREATE DATABASE \"${CREATED_STAGING_DB}\";" >/dev/null 2>&1; then
        CREATED_STAGING_DB=""
        echo "[RESTORE] BLOCKED (fail-closed): Tidak dapat membuat database staging terisolasi. Berikan --staging-database-url agar target tidak dimodifikasi sebelum verifikasi." >&2
        exit 2
    fi
fi

echo "[RESTORE] Phase 2b-verify: Verifying live PostgreSQL cluster & database OID isolation between staging and target..."
if ! "${PYTHON_BIN}" - "${DATABASE_URL}" "${EFFECTIVE_STAGING_DB_URL}" << 'PYEOF'
import subprocess, sys, urllib.parse as u

target_url = sys.argv[1]
staging_url = sys.argv[2]

if not staging_url or not staging_url.strip():
    print("[RESTORE] BLOCKED (fail-closed): URL database staging kosong.", file=sys.stderr)
    sys.exit(2)

ps = u.urlparse(staging_url)
if not ps.path.lstrip("/"):
    print("[RESTORE] BLOCKED (fail-closed): Nama database staging tidak valid.", file=sys.stderr)
    sys.exit(2)

identity_sql = (
    "SELECT "
    "(SELECT system_identifier::text FROM pg_control_system()) || '|' || "
    "COALESCE(inet_server_addr()::text, 'unix') || ':' || COALESCE(inet_server_port()::text, '0') || '|' || "
    "current_database() || '|' || "
    "(SELECT oid::text FROM pg_database WHERE datname = current_database());"
)

def fetch_identity(db_url: str, label: str) -> tuple[str, str, str, str]:
    proc = subprocess.run(
        ["psql", db_url, "-v", "ON_ERROR_STOP=1", "-t", "-A", "-c", identity_sql],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        print(
            f"[RESTORE] BLOCKED (fail-closed): Tidak dapat membuktikan identitas live database {label} "
            f"(psql rc={proc.returncode}): {proc.stderr.strip()}",
            file=sys.stderr,
        )
        sys.exit(2)
    raw = proc.stdout.strip().splitlines()[-1].strip() if proc.stdout.strip() else ""
    parts = raw.split("|")
    if len(parts) != 4 or not parts[0] or not parts[2] or not parts[3]:
        print(f"[RESTORE] BLOCKED (fail-closed): Identitas database {label} tidak lengkap: '{raw}'", file=sys.stderr)
        sys.exit(2)
    return parts[0], parts[1], parts[2], parts[3]

t_sysid, t_addr, t_db, t_oid = fetch_identity(target_url, "target")
s_sysid, s_addr, s_db, s_oid = fetch_identity(staging_url, "staging")

if t_sysid == s_sysid and (t_oid == s_oid or t_db == s_db):
    print(
        f"[RESTORE] BLOCKED (fail-closed): Database staging ('{s_db}', oid={s_oid}, cluster={s_sysid}) "
        f"mengarah ke database target yang sama ('{t_db}', oid={t_oid}, cluster={t_sysid})! "
        "Menolak pg_restore untuk melindungi database target.",
        file=sys.stderr,
    )
    sys.exit(2)

print(
    f"[RESTORE] Staging isolation verified: staging=({s_db}, oid={s_oid}, cluster={s_sysid}) "
    f"!= target=({t_db}, oid={t_oid}, cluster={t_sysid})"
)
PYEOF
then
    exit 2
fi

echo "[RESTORE] Phase 2c: Restoring dump into isolated staging database..."
pg_restore --clean --if-exists --no-owner --no-privileges \
    --dbname="${EFFECTIVE_STAGING_DB_URL}" \
    "${WORK_TMP}/database.dump"

echo "[RESTORE] Phase 2d: Running fail-closed reconciliation, DB-attachment & ArchiveRecord SHA-256 verification in isolated staging..."
STAGED_ARC_ENV="${STAGED_ARCHIVE_DIR}"
if [ "${HAS_STAGED_ARCHIVES}" != "1" ]; then
    STAGED_ARC_ENV="${STAGED_PRIVATE_DIR}/archives"
fi
if [ -n "${SNAPSHOT_TS}" ]; then
    DATABASE_URL="${EFFECTIVE_STAGING_DB_URL}" PRIVATE_STORAGE_ROOT="${STAGED_PRIVATE_DIR}" ARCHIVE_ROOT="${STAGED_ARC_ENV}" \
        "${PYTHON_BIN}" -m django reconcile_deletions --apply --verify-attachments \
        --private-storage-root "${STAGED_PRIVATE_DIR}" \
        --snapshot-timestamp "${SNAPSHOT_TS}" "$@"
else
    DATABASE_URL="${EFFECTIVE_STAGING_DB_URL}" PRIVATE_STORAGE_ROOT="${STAGED_PRIVATE_DIR}" ARCHIVE_ROOT="${STAGED_ARC_ENV}" \
        "${PYTHON_BIN}" -m django reconcile_deletions --apply --verify-attachments \
        --private-storage-root "${STAGED_PRIVATE_DIR}" "$@"
fi

echo "[RESTORE] Phase 2e: Running Django system check in isolated staging..."
DATABASE_URL="${EFFECTIVE_STAGING_DB_URL}" PRIVATE_STORAGE_ROOT="${STAGED_PRIVATE_DIR}" ARCHIVE_ROOT="${STAGED_ARC_ENV}" \
    "${PYTHON_BIN}" -m django check

# 8. PHASE 3 (PROMOTE TO TARGET WITH UNIFIED ROLLBACK): Only reached after 100% of isolated staging checks pass!
echo "[RESTORE] Phase 3a: Dumping verified staging database & fail-closed pre-promotion target backup for unified rollback..."
if ! pg_dump --format=custom --no-owner --no-privileges "${EFFECTIVE_STAGING_DB_URL}" \
    -f "${WORK_TMP}/verified_reconciled.dump" || [ ! -s "${WORK_TMP}/verified_reconciled.dump" ] || \
    ! pg_restore --list "${WORK_TMP}/verified_reconciled.dump" >/dev/null 2>&1; then
    echo "[RESTORE] BLOCKED (fail-closed): Gagal membuat/memvalidasi dump database staging terverifikasi; target tidak diubah." >&2
    exit 1
fi
if ! pg_dump --format=custom --no-owner --no-privileges "${DATABASE_URL}" \
    -f "${PRE_PROMOTE_DB_DUMP}" || [ ! -s "${PRE_PROMOTE_DB_DUMP}" ] || \
    ! pg_restore --list "${PRE_PROMOTE_DB_DUMP}" >/dev/null 2>&1; then
    echo "[RESTORE] BLOCKED (fail-closed): Gagal membuat/memvalidasi pre-promotion backup database target; promosi dibatalkan tanpa mengubah target." >&2
    exit 1
fi

PROMOTION_IN_PROGRESS="1"

echo "[RESTORE] Phase 3b: Promoting verified private storage into ${PRIVATE_DIR}..."
if [ -e "${PRIVATE_DIR}" ]; then
    PRIVATE_EXISTED_BEFORE="1"
else
    PRIVATE_EXISTED_BEFORE="0"
fi
if ! mkdir -p "$(dirname "${PRIVATE_DIR}")"; then
    rollback_promotion || true
    echo "[RESTORE] ERROR: Gagal menyiapkan direktori induk PRIVATE_STORAGE_ROOT; rollback terpadu selesai." >&2
    exit 1
fi
if ! rm -rf "${PREV_PRIVATE_BAK}"; then
    rollback_promotion || true
    echo "[RESTORE] ERROR: Gagal membersihkan direktori backup lama ${PREV_PRIVATE_BAK}; rollback terpadu selesai." >&2
    exit 1
fi
if [ "${PRIVATE_EXISTED_BEFORE}" = "1" ]; then
    if ! mv "${PRIVATE_DIR}" "${PREV_PRIVATE_BAK}"; then
        rollback_promotion || true
        echo "[RESTORE] ERROR: Gagal memindahkan PRIVATE_STORAGE_ROOT lama ke ${PREV_PRIVATE_BAK}; promosi dibatalkan." >&2
        exit 1
    fi
    PRIVATE_MOVED_TO_BAK="1"
fi
PRIVATE_PROMOTION_ATTEMPTED="1"
if ! mv "${STAGED_PRIVATE_DIR}" "${PRIVATE_DIR}"; then
    rollback_promotion || true
    echo "[RESTORE] ERROR: Gagal mempromosikan direktori private storage; rollback terpadu selesai." >&2
    exit 1
fi
PRIVATE_PROMOTED="1"

if [ "${HAS_STAGED_ARCHIVES}" = "1" ] && [ -n "${ARCHIVE_DIR}" ]; then
    echo "[RESTORE] Phase 3b-archives: Promoting verified archive storage into ${ARCHIVE_DIR}..."
    if [ -e "${ARCHIVE_DIR}" ]; then
        ARCHIVE_EXISTED_BEFORE="1"
    else
        ARCHIVE_EXISTED_BEFORE="0"
    fi
    if ! mkdir -p "$(dirname "${ARCHIVE_DIR}")"; then
        rollback_promotion || true
        echo "[RESTORE] ERROR: Gagal menyiapkan direktori induk ARCHIVE_ROOT; rollback terpadu selesai." >&2
        exit 1
    fi
    if ! rm -rf "${PREV_ARCHIVE_BAK}"; then
        rollback_promotion || true
        echo "[RESTORE] ERROR: Gagal membersihkan direktori backup lama ${PREV_ARCHIVE_BAK}; rollback terpadu selesai." >&2
        exit 1
    fi
    if [ "${ARCHIVE_EXISTED_BEFORE}" = "1" ]; then
        if ! mv "${ARCHIVE_DIR}" "${PREV_ARCHIVE_BAK}"; then
            rollback_promotion || true
            echo "[RESTORE] ERROR: Gagal memindahkan direktori ARCHIVE_ROOT lama ke ${PREV_ARCHIVE_BAK}; rollback terpadu selesai." >&2
            exit 1
        fi
        ARCHIVE_MOVED_TO_BAK="1"
    fi
    ARCHIVE_PROMOTION_ATTEMPTED="1"
    if ! mv "${STAGED_ARCHIVE_DIR}" "${ARCHIVE_DIR}"; then
        rollback_promotion || true
        echo "[RESTORE] ERROR: Gagal mempromosikan direktori ARCHIVE_ROOT; rollback terpadu selesai." >&2
        exit 1
    fi
    ARCHIVE_PROMOTED="1"
fi

echo "[RESTORE] Phase 3c: Promoting reconciled database into target ${TARGET_DB_NAME} (${ENV_NAME})..."
DB_PROMOTION_STARTED="1"
if ! psql "${DATABASE_URL}" -v ON_ERROR_STOP=1 -c "DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;" || \
   ! pg_restore --no-owner --no-privileges \
    --dbname="${DATABASE_URL}" \
    "${WORK_TMP}/verified_reconciled.dump"; then
    rollback_promotion || true
    echo "[RESTORE] ERROR: Gagal mempromosikan database target; rollback terpadu selesai." >&2
    exit 1
fi

echo "[RESTORE] Phase 3d: Final post-promotion verification on target (previous backups retained until verified)..."
TARGET_ARC_ENV="${ARCHIVE_DIR:-${PRIVATE_DIR}/archives}"
if ! PRIVATE_STORAGE_ROOT="${PRIVATE_DIR}" ARCHIVE_ROOT="${TARGET_ARC_ENV}" "${PYTHON_BIN}" -m django reconcile_deletions --verify-attachments --private-storage-root "${PRIVATE_DIR}" "$@" || \
   ! PRIVATE_STORAGE_ROOT="${PRIVATE_DIR}" ARCHIVE_ROOT="${TARGET_ARC_ENV}" "${PYTHON_BIN}" -m django check; then
    rollback_promotion || true
    echo "[RESTORE] ERROR: Verifikasi pasca-promosi pada target gagal; rollback terpadu ke kondisi pra-promosi selesai." >&2
    exit 1
fi

PROMOTION_IN_PROGRESS="0"
rm -rf "${PREV_PRIVATE_BAK}"
if [ -n "${PREV_ARCHIVE_BAK}" ]; then
    rm -rf "${PREV_ARCHIVE_BAK}"
fi

echo "[RESTORE] Verified isolated restore completed cleanly in ${ENV_NAME} (${TARGET_DB_NAME}). Plaintext temp files & staging DB removed."
