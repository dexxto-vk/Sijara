"""Public liveness (/healthz/) and restricted internal diagnostic readiness (/healthz/ready/) endpoints."""
import hmac
import json
import os
import shutil
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.http import JsonResponse

from config.version import (
    ARCHIVE_ENVELOPE_FORMAT,
    BACKUP_ENVELOPE_FORMAT,
    DOC_ENVELOPE_FORMAT,
    SIJARA_VERSION,
)


def _check_database() -> bool:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            return cursor.fetchone()[0] == 1
    except Exception:
        return False


def _check_dir_accessible(path_obj: Path) -> bool:
    """Non-destructive directory writability check (NEVER creates or unlinks files per HTTP request)."""
    try:
        if not path_obj.exists():
            path_obj.mkdir(parents=True, exist_ok=True)
        return path_obj.is_dir() and os.access(str(path_obj), os.R_OK | os.W_OK)
    except Exception:
        return False


def _is_authorized_for_diagnostics(request) -> bool:
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False) and getattr(user, "is_admin_role", False):
        return True
    configured_token = (getattr(settings, "HEALTH_DIAGNOSTICS_TOKEN", "") or "").strip()
    supplied_token = (request.headers.get("X-Sijara-Health-Token") or "").strip()
    if configured_token and supplied_token:
        return hmac.compare_digest(configured_token, supplied_token)
    return False


def _read_json_file_safe(path: Path) -> dict | None:
    try:
        if path.exists() and path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return None


def healthz_view(request):
    """
    Minimal public liveness & basic readiness probe:
    - Zero disk writes/unlinks per request (eliminates I/O DoS and .healthz_probe race condition).
    - Never exposes SIJARA_ENVIRONMENT, version, paths, or internal diagnostics to unauthenticated callers.
    """
    db_ok = _check_database()
    storage_ok = _check_dir_accessible(Path(settings.PRIVATE_STORAGE_ROOT))
    healthy = db_ok and storage_ok
    payload = {
        "status": "ok" if healthy else "degraded",
        "database": "ok" if db_ok else "error",
        "private_storage": "ok" if storage_ok else "error",
    }
    resp = JsonResponse(payload, status=200 if healthy else 503)
    resp["Cache-Control"] = "no-store"
    return resp


def healthz_ready_view(request):
    """
    Restricted internal diagnostic readiness endpoint (ADMIN or valid X-Sijara-Health-Token only).
    Reports application/format versions, DB, storage, archive root, worker heartbeat, import backlog,
    last maintenance status, deletion ledger state, and disk usage.
    """
    if not _is_authorized_for_diagnostics(request):
        return JsonResponse({"detail": "Akses diagnostik internal ditolak."}, status=403)

    from apps.imports.models import ImportJob
    from apps.retention.archive_services import get_archive_storage_root
    from apps.retention.deletion_ledger import resolve_ledger_paths

    db_ok = _check_database()
    priv_root = Path(settings.PRIVATE_STORAGE_ROOT)
    arc_root = get_archive_storage_root()
    gov_dir = Path(getattr(settings, "DELETION_LEDGER_DIR", Path(settings.BASE_DIR) / "external_governance"))

    priv_ok = _check_dir_accessible(priv_root)
    arc_ok = _check_dir_accessible(arc_root)

    queue_backlog = {}
    if db_ok:
        queue_backlog = {
            "queued": ImportJob.objects.filter(status=ImportJob.Status.QUEUED).count(),
            "running": ImportJob.objects.filter(status=ImportJob.Status.RUNNING).count(),
            "failed": ImportJob.objects.filter(status=ImportJob.Status.FAILED).count(),
        }

    worker_hb = _read_json_file_safe(gov_dir / "worker_heartbeat.json")
    last_maint = _read_json_file_safe(gov_dir / "maintenance_last_run.json")
    lpath, cpath, used_legacy = resolve_ledger_paths()

    disk_info = {}
    try:
        usage = shutil.disk_usage(str(priv_root))
        disk_info = {
            "total_bytes": usage.total,
            "free_bytes": usage.free,
            "used_pct": round((usage.used / usage.total) * 100.0, 2) if usage.total else 0.0,
        }
    except OSError:
        disk_info = {"error": "unavailable"}

    healthy = db_ok and priv_ok and arc_ok
    payload = {
        "status": "ok" if healthy else "degraded",
        "version": SIJARA_VERSION,
        "formats": {
            "document": DOC_ENVELOPE_FORMAT,
            "archive": ARCHIVE_ENVELOPE_FORMAT,
            "backup": BACKUP_ENVELOPE_FORMAT,
        },
        "environment": getattr(settings, "SIJARA_ENVIRONMENT", "LOCAL"),
        "database": "ok" if db_ok else "error",
        "private_storage": "ok" if priv_ok else "error",
        "archive_storage": "ok" if arc_ok else "error",
        "import_queue_backlog": queue_backlog,
        "worker_heartbeat": worker_hb or {"status": "not_reported"},
        "last_maintenance": last_maint or {"status": "not_reported"},
        "deletion_ledger": {
            "ledger_exists": lpath.exists(),
            "checkpoint_exists": cpath.exists(),
            "used_legacy_path": used_legacy,
        },
        "disk_usage": disk_info,
    }
    resp = JsonResponse(payload, status=200 if healthy else 503)
    resp["Cache-Control"] = "no-store, private"
    return resp
