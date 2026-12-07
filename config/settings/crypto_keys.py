"""Hybrid RFC 5869 HKDF-SHA256 key derivation with backward-compatible explicit per-domain key overrides."""
import base64
from collections.abc import Mapping

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.core.exceptions import ImproperlyConfigured

HKDF_SALT = b"sijara-hkdf-domain-separation-v1"
MIN_MASTER_KEY_LENGTH = 32

DOMAIN_ENV_MAP = {
    "NIK_ENCRYPTION_KEY": "nik_encryption",
    "NIK_HASH_PEPPER": "nik_hash_pepper",
    "ARCHIVE_ENCRYPTION_KEY": "archive_encryption",
    "MFA_ENCRYPTION_KEY": "mfa_encryption",
    "BACKUP_ENCRYPTION_KEY": "backup_encryption",
    "DELETION_LEDGER_HMAC_KEY": "deletion_ledger_hmac",
}

DISTINCT_KEY_NAMES = (
    "NIK_ENCRYPTION_KEY",
    "ARCHIVE_ENCRYPTION_KEY",
    "MFA_ENCRYPTION_KEY",
    "BACKUP_ENCRYPTION_KEY",
    "DELETION_LEDGER_HMAC_KEY",
)


def derive_domain_key(master_key: str, domain: str) -> str:
    """Deterministically derive a 32-byte domain-separated subkey using RFC 5869 HKDF-SHA256."""
    cleaned_master = (master_key or "").strip()
    if len(cleaned_master) < MIN_MASTER_KEY_LENGTH:
        raise ImproperlyConfigured(
            f"SIJARA_MASTER_KEY minimal harus {MIN_MASTER_KEY_LENGTH} karakter (fail-closed)."
        )
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=HKDF_SALT,
        info=f"sijara:domain:{domain}:v1".encode(),
    )
    raw = hkdf.derive(cleaned_master.encode())
    return base64.urlsafe_b64encode(raw).decode("ascii")


def resolve_strict_crypto_keys(env: Mapping[str, str]) -> dict[str, str]:
    """
    Resolve SECRET_KEY + 6 cryptographic domain keys for staging/production:
    - Uses explicit per-domain env var when set (100% backward-compatible).
    - Falls back to RFC 5869 HKDF-SHA256 derivation from SIJARA_MASTER_KEY when provided.
    - Fails closed if SECRET_KEY or any domain key cannot be resolved, or if the 5 core keys are not distinct.
    """
    secret_key = (env.get("SECRET_KEY") or "").strip()
    if not secret_key:
        raise ImproperlyConfigured("SECRET_KEY wajib dikonfigurasi pada lingkungan staging/production.")

    master_key = (env.get("SIJARA_MASTER_KEY") or "").strip()
    resolved: dict[str, str] = {"SECRET_KEY": secret_key}

    missing: list[str] = []
    for env_name, domain in DOMAIN_ENV_MAP.items():
        explicit = (env.get(env_name) or "").strip()
        if explicit:
            resolved[env_name] = explicit
        elif master_key:
            resolved[env_name] = derive_domain_key(master_key, domain)
        else:
            missing.append(env_name)

    if missing:
        raise ImproperlyConfigured(
            f"Kunci kriptografi wajib diisi ({', '.join(missing)}) atau sediakan SIJARA_MASTER_KEY (>= 32 karakter)."
        )

    distinct_values = {resolved[name] for name in DISTINCT_KEY_NAMES}
    if len(distinct_values) < len(DISTINCT_KEY_NAMES):
        raise ImproperlyConfigured(
            "NIK_ENCRYPTION_KEY, ARCHIVE_ENCRYPTION_KEY, MFA_ENCRYPTION_KEY, BACKUP_ENCRYPTION_KEY, "
            "dan DELETION_LEDGER_HMAC_KEY harus 5 kunci yang berbeda satu sama lain."
        )

    return resolved
