"""Production settings (strict security, mandatory privileged MFA, 5 distinct keys or HKDF master key, shared DB cache)."""
import os

from .base import *  # noqa: F401, F403
from .crypto_keys import resolve_strict_crypto_keys

SIJARA_ENVIRONMENT = "PRODUCTION"
DEBUG = False
REQUIRE_PRIVILEGED_MFA = True
ENABLE_DJANGO_ADMIN = os.environ.get("ENABLE_DJANGO_ADMIN", "False").lower() == "true"

_CRYPTO_KEYS = resolve_strict_crypto_keys(os.environ, require_independent_ops_keys=True)
SECRET_KEY = _CRYPTO_KEYS["SECRET_KEY"]
NIK_ENCRYPTION_KEY = _CRYPTO_KEYS["NIK_ENCRYPTION_KEY"]
NIK_HASH_PEPPER = _CRYPTO_KEYS["NIK_HASH_PEPPER"]
ARCHIVE_ENCRYPTION_KEY = _CRYPTO_KEYS["ARCHIVE_ENCRYPTION_KEY"]
MFA_ENCRYPTION_KEY = _CRYPTO_KEYS["MFA_ENCRYPTION_KEY"]
BACKUP_ENCRYPTION_KEY = _CRYPTO_KEYS["BACKUP_ENCRYPTION_KEY"]
DELETION_LEDGER_HMAC_KEY = _CRYPTO_KEYS["DELETION_LEDGER_HMAC_KEY"]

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
