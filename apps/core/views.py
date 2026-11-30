"""Health check endpoint (/healthz/) for container orchestration and uptime monitoring."""
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.http import JsonResponse


def healthz_view(request):
    """Verify database connectivity and PRIVATE_STORAGE_ROOT accessibility without exposing secrets."""
    db_ok = False
    storage_ok = False

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            db_ok = cursor.fetchone()[0] == 1
    except Exception:
        db_ok = False

    try:
        root = Path(settings.PRIVATE_STORAGE_ROOT)
        root.mkdir(parents=True, exist_ok=True)
        probe = root / ".healthz_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        storage_ok = True
    except Exception:
        storage_ok = False

    healthy = db_ok and storage_ok
    payload = {
        "status": "ok" if healthy else "degraded",
        "database": "ok" if db_ok else "error",
        "private_storage": "ok" if storage_ok else "error",
        "environment": getattr(settings, "SIJARA_ENVIRONMENT", "LOCAL"),
        "version": "0.8.0",
    }
    return JsonResponse(payload, status=200 if healthy else 503)
