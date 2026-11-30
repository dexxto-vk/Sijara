"""Test settings supporting both lightweight SQLite in-memory and live PostgreSQL via DATABASE_URL."""
import os

import dj_database_url

from .base import *  # noqa: F401, F403

SIJARA_ENVIRONMENT = "TEST"
DEBUG = False
REQUIRE_PRIVILEGED_MFA = False

TEST_DB_URL = os.environ.get("TEST_DATABASE_URL", "")
if TEST_DB_URL:
    DATABASES = {
        "default": dj_database_url.parse(TEST_DB_URL, conn_max_age=0),
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": ":memory:",
        }
    }

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
