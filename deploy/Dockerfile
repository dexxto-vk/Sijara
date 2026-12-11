FROM python:3.11-slim

ARG SIJARA_VERSION=1.0.0-rc.3
LABEL org.opencontainers.image.title="SIJARA" \
      org.opencontainers.image.description="Sistem Informasi Kesehatan Jiwa — Puskesmas Kecamatan Cilandak" \
      org.opencontainers.image.version="${SIJARA_VERSION}"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq-dev curl ca-certificates gnupg \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
    && . /etc/os-release \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-16 \
    && rm -rf /var/lib/apt/lists/* \
    && addgroup --system sijara \
    && adduser --system --ingroup sijara sijara

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p /app/staticfiles /data/private_storage /data/archives /data/external_governance \
    && DJANGO_SETTINGS_MODULE=config.settings.local python manage.py collectstatic --noinput \
    && chmod +x /app/deploy/entrypoint.sh /app/deploy/scripts/backup.sh /app/deploy/scripts/restore.sh \
    && chown -R sijara:sijara /app /data/private_storage /data/archives /data/external_governance

USER sijara

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${PORT:-8000}/healthz/" || exit 1

ENTRYPOINT ["/app/deploy/entrypoint.sh"]
