"""Production settings (strict security, mandatory privileged MFA, 5 distinct cryptographic keys, shared DB cache)."""
import os

from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F401, F403

SIJARA_ENVIRONMENT = "PRODUCTION"
DEBUG = False
REQUIRE_PRIVILEGED_MFA = True

SECRET_KEY = os.environ["SECRET_KEY"]
NIK_ENCRYPTION_KEY = os.environ["NIK_ENCRYPTION_KEY"]
NIK_HASH_PEPPER = os.environ["NIK_HASH_PEPPER"]
ARCHIVE_ENCRYPTION_KEY = os.environ["ARCHIVE_ENCRYPTION_KEY"]
MFA_ENCRYPTION_KEY = os.environ["MFA_ENCRYPTION_KEY"]
BACKUP_ENCRYPTION_KEY = os.environ["BACKUP_ENCRYPTION_KEY"]
DELETION_LEDGER_HMAC_KEY = os.environ["DELETION_LEDGER_HMAC_KEY"]

if (
    len(
        {
            NIK_ENCRYPTION_KEY,
            ARCHIVE_ENCRYPTION_KEY,
            MFA_ENCRYPTION_KEY,
            BACKUP_ENCRYPTION_KEY,
            DELETION_LEDGER_HMAC_KEY,
        }
    )
    < 5
):
    raise ImproperlyConfigured(
        "NIK_ENCRYPTION_KEY, ARCHIVE_ENCRYPTION_KEY, MFA_ENCRYPTION_KEY, BACKUP_ENCRYPTION_KEY, "
        "dan DELETION_LEDGER_HMAC_KEY harus 5 kunci yang berbeda satu sama lain."
    )

# Shared multi-worker cache backed by PostgreSQL (avoids LocMemCache drift across Gunicorn workers)
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "sijara_cache_table",
    }
}

SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_SSL_REDIRECT = True
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
