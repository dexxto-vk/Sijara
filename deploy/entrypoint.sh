#!/usr/bin/env sh
set -eu

mkdir -p \
    "${PRIVATE_STORAGE_ROOT:-/data/private_storage}" \
    "${ARCHIVE_ROOT:-/data/archives}" \
    "${DELETION_LEDGER_DIR:-/data/external_governance}" || true

if [ "${RUN_MIGRATIONS_ON_STARTUP:-true}" = "true" ]; then
    echo "[SIJARA] Running database migrations..."
    python manage.py migrate --noinput

    echo "[SIJARA] Ensuring shared DatabaseCache table exists..."
    python manage.py createcachetable sijara_cache_table || true
fi

if [ ! -d /app/staticfiles ] || [ -z "$(ls -A /app/staticfiles 2>/dev/null || true)" ]; then
    echo "[SIJARA] Collecting static assets for WhiteNoise..."
    python manage.py collectstatic --noinput
fi

APP_PORT="${PORT:-8000}"
echo "[SIJARA] Starting Gunicorn on 0.0.0.0:${APP_PORT}..."
exec gunicorn config.wsgi:application \
    --bind "0.0.0.0:${APP_PORT}" \
    --workers "${GUNICORN_WORKERS:-3}" \
    --timeout "${GUNICORN_TIMEOUT:-60}" \
    --access-logfile - \
    --error-logfile -
