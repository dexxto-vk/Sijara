#!/usr/bin/env sh
set -eu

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

echo "[SIJARA] Starting Gunicorn..."
exec gunicorn config.wsgi:application \
    --bind 0.0.0.0:8000 \
    --workers "${GUNICORN_WORKERS:-3}" \
    --timeout "${GUNICORN_TIMEOUT:-60}" \
    --access-logfile - \
    --error-logfile -
