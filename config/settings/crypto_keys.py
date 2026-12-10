"""Unified RFC 5869 HKDF-SHA256 key derivation and strict cryptographic key contract.

Shared by Django settings, management commands, standalone CLI (`apps.retention.backup_crypto`),
and shell scripts (`deploy/scripts/backup.sh`, `deploy/scripts/restore.sh`) so every operational
surface resolves the exact same domain keys and fails closed on missing or colliding secrets.

Recommended Staging / Production separation (4 independent secrets):
  1. SECRET_KEY                — Django signing/session secret (>= 50 chars)
  2. SIJARA_MASTER_KEY         — Application master key (derives NIK, PEPPER, ARCHIVE, MFA via HKDF)
                                 OR explicit NIK_ENCRYPTION_KEY, NIK_HASH_PEPPER, ARCHIVE_ENCRYPTION_KEY, MFA_ENCRYPTION_KEY
  3. BACKUP_ENCRYPTION_KEY     — Independent AES-256-GCM backup key
  4. DELETION_LEDGER_HMAC_KEY  — Independent HMAC-SHA256 deletion ledger & production-approval key

Backward compatibility:
  - Explicit per-domain keys always take precedence over SIJARA_MASTER_KEY derivation.
  - SIJARA_MASTER_KEY_PREVIOUS automatically derives previous-generation domain keys for rotation.
  - Legacy v0.9.0 single-master-key deployments can set SIJARA_ALLOW_DERIVED_OPS_KEYS=true during
    controlled key migration to independent BACKUP_ENCRYPTION_KEY / DELETION_LEDGER_HMAC_KEY.
"""
from __future__ import annotations

import argparse
import base64
import os
import sys
from collections.abc import Mapping

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

try:
    from django.core.exceptions import ImproperlyConfigured
except Exception:  # pragma: no cover - standalone shell/CLI fallback without Django
    class ImproperlyConfigured(ValueError):  # type: ignore[no-redef]
        pass


HKDF_SALT = b"sijara-hkdf-domain-separation-v1"
MIN_MASTER_KEY_LENGTH = 32

APP_DOMAIN_ENV_MAP = {
    "NIK_ENCRYPTION_KEY": "nik_encryption",
    "NIK_HASH_PEPPER": "nik_hash_pepper",
    "ARCHIVE_ENCRYPTION_KEY": "archive_encryption",
    "MFA_ENCRYPTION_KEY": "mfa_encryption",
}

OPS_DOMAIN_ENV_MAP = {
    "BACKUP_ENCRYPTION_KEY": "backup_encryption",
    "DELETION_LEDGER_HMAC_KEY": "deletion_ledger_hmac",
}

DOMAIN_ENV_MAP = {
    **APP_DOMAIN_ENV_MAP,
    **OPS_DOMAIN_ENV_MAP,
}

DISTINCT_KEY_NAMES = (
    "NIK_ENCRYPTION_KEY",
    "ARCHIVE_ENCRYPTION_KEY",
    "MFA_ENCRYPTION_KEY",
    "BACKUP_ENCRYPTION_KEY",
    "DELETION_LEDGER_HMAC_KEY",
)


def _truthy(raw: str | None) -> bool:
    return (raw or "").strip().lower() in {"1", "true", "yes", "on"}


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


def resolve_previous_domain_keys(env: Mapping[str, str], env_name: str) -> list[tuple[str | None, str]]:
    """
    Collect previous-generation keys for `env_name` from:
      1) Explicit `<env_name>_PREVIOUS` (comma-separated `key_id:secret` or `secret`)
      2) `SIJARA_MASTER_KEY_PREVIOUS` (comma-separated `key_id:master` or `master`), derived via HKDF
    """
    domain = DOMAIN_ENV_MAP.get(env_name)
    results: list[tuple[str | None, str]] = []
    seen: set[str] = set()

    explicit_prev = (env.get(f"{env_name}_PREVIOUS") or "").strip()
    for item in explicit_prev.split(","):
        item = item.strip()
        if not item:
            continue
        if ":" in item:
            kid, kval = item.split(":", 1)
            kid_clean, kval_clean = kid.strip() or None, kval.strip()
        else:
            kid_clean, kval_clean = None, item
        if kval_clean and kval_clean not in seen:
            seen.add(kval_clean)
            results.append((kid_clean, kval_clean))

    master_prev = (env.get("SIJARA_MASTER_KEY_PREVIOUS") or "").strip()
    if domain and master_prev:
        for idx, item in enumerate(master_prev.split(","), start=1):
            item = item.strip()
            if not item:
                continue
            if ":" in item:
                kid, mval = item.split(":", 1)
                kid_clean, mval_clean = kid.strip() or f"mprev{idx}", mval.strip()
            else:
                kid_clean, mval_clean = f"mprev{idx}", item
            if len(mval_clean) >= MIN_MASTER_KEY_LENGTH:
                derived = derive_domain_key(mval_clean, domain)
                if derived not in seen:
                    seen.add(derived)
                    results.append((kid_clean, derived))

    return results


def resolve_ops_key(
    env: Mapping[str, str],
    env_name: str,
    *,
    environment: str | None = None,
    allow_master_fallback: bool | None = None,
) -> str:
    """
    Resolve an operational key (`BACKUP_ENCRYPTION_KEY` or `DELETION_LEDGER_HMAC_KEY`) consistently
    across Django, management commands, backup_crypto CLI, and backup/restore shell scripts.

    In STAGING/PRODUCTION, explicit independent operational keys are required by default unless
    `SIJARA_ALLOW_DERIVED_OPS_KEYS=true` is explicitly enabled for a controlled migration from v0.9.0.
    """
    if env_name not in OPS_DOMAIN_ENV_MAP:
        raise ImproperlyConfigured(f"Kunci operasional tidak dikenal: {env_name}")

    explicit = (env.get(env_name) or "").strip()
    if explicit:
        return explicit

    eff_env = (environment or env.get("SIJARA_ENVIRONMENT") or "").strip().upper()
    if allow_master_fallback is None:
        if eff_env in {"PRODUCTION", "STAGING"}:
            allow_master_fallback = _truthy(env.get("SIJARA_ALLOW_DERIVED_OPS_KEYS"))
        else:
            allow_master_fallback = True

    master_key = (env.get("SIJARA_MASTER_KEY") or "").strip()
    if master_key and allow_master_fallback:
        return derive_domain_key(master_key, OPS_DOMAIN_ENV_MAP[env_name])

    if eff_env in {"PRODUCTION", "STAGING"} and master_key and not allow_master_fallback:
        raise ImproperlyConfigured(
            f"{env_name} wajib dikonfigurasi terpisah dan independen dari SIJARA_MASTER_KEY pada lingkungan {eff_env} "
            "(fail-closed). Untuk migrasi sementara dari v0.9.0, setel SIJARA_ALLOW_DERIVED_OPS_KEYS=true."
        )

    raise ImproperlyConfigured(
        f"{env_name} wajib dikonfigurasi (atau sediakan SIJARA_MASTER_KEY >= {MIN_MASTER_KEY_LENGTH} karakter pada non-produksi)."
    )


def resolve_strict_crypto_keys(
    env: Mapping[str, str],
    *,
    require_independent_ops_keys: bool = False,
) -> dict[str, str]:
    """
    Resolve SECRET_KEY + 6 cryptographic domain keys for staging/production:
    - Uses explicit per-domain env var when set (100% backward-compatible).
    - Falls back to RFC 5869 HKDF-SHA256 derivation from SIJARA_MASTER_KEY when permitted.
    - When `require_independent_ops_keys=True` (default in staging/production unless
      `SIJARA_ALLOW_DERIVED_OPS_KEYS=true`), requires independent BACKUP_ENCRYPTION_KEY and
      DELETION_LEDGER_HMAC_KEY distinct from SECRET_KEY and SIJARA_MASTER_KEY.
    - Fails closed if SECRET_KEY or any domain key cannot be resolved, or if the 5 core keys collide.
    """
    secret_key = (env.get("SECRET_KEY") or "").strip()
    if not secret_key:
        raise ImproperlyConfigured("SECRET_KEY wajib dikonfigurasi pada lingkungan staging/production.")

    master_key = (env.get("SIJARA_MASTER_KEY") or "").strip()
    allow_derived_ops = (not require_independent_ops_keys) or _truthy(env.get("SIJARA_ALLOW_DERIVED_OPS_KEYS"))
    resolved: dict[str, str] = {"SECRET_KEY": secret_key}

    missing: list[str] = []
    for env_name, domain in DOMAIN_ENV_MAP.items():
        explicit = (env.get(env_name) or "").strip()
        if explicit:
            resolved[env_name] = explicit
        elif env_name in OPS_DOMAIN_ENV_MAP and not allow_derived_ops:
            missing.append(env_name)
        elif master_key:
            resolved[env_name] = derive_domain_key(master_key, domain)
        else:
            missing.append(env_name)

    if missing:
        if require_independent_ops_keys and master_key and all(m in OPS_DOMAIN_ENV_MAP for m in missing):
            raise ImproperlyConfigured(
                f"Kunci operasional terpisah wajib diisi di staging/production ({', '.join(missing)}) "
                "agar terisolasi dari SIJARA_MASTER_KEY aplikasi."
            )
        raise ImproperlyConfigured(
            f"Kunci kriptografi wajib diisi ({', '.join(missing)}) atau sediakan SIJARA_MASTER_KEY (>= {MIN_MASTER_KEY_LENGTH} karakter)."
        )

    distinct_values = {resolved[name] for name in DISTINCT_KEY_NAMES}
    if len(distinct_values) < len(DISTINCT_KEY_NAMES):
        raise ImproperlyConfigured(
            "NIK_ENCRYPTION_KEY, ARCHIVE_ENCRYPTION_KEY, MFA_ENCRYPTION_KEY, BACKUP_ENCRYPTION_KEY, "
            "dan DELETION_LEDGER_HMAC_KEY harus 5 kunci yang berbeda satu sama lain."
        )

    # Ensure operational keys never reuse SECRET_KEY or raw SIJARA_MASTER_KEY
    for op_name in OPS_DOMAIN_ENV_MAP:
        if resolved[op_name] == secret_key or (master_key and resolved[op_name] == master_key):
            raise ImproperlyConfigured(
                f"{op_name} tidak boleh sama dengan SECRET_KEY atau SIJARA_MASTER_KEY."
            )
    if master_key and master_key == secret_key:
        raise ImproperlyConfigured("SIJARA_MASTER_KEY tidak boleh sama dengan SECRET_KEY.")

    return resolved


def _cli_main(argv: list[str] | None = None) -> int:
    """Safe CLI validator for shell scripts (NEVER prints secret values)."""
    parser = argparse.ArgumentParser(description="Validasi kontrak kunci operasional SIJARA (tanpa mencetak rahasia).")
    parser.add_argument(
        "mode",
        choices=["check-backup", "check-restore"],
        help="Mode validasi kunci operasional.",
    )
    parser.add_argument(
        "--environment",
        default=os.environ.get("SIJARA_ENVIRONMENT", ""),
        help="Nama lingkungan operasional (LOCAL/SIMULATION/TEST/STAGING/PRODUCTION).",
    )
    args = parser.parse_args(argv)
    eff_env = (args.environment or "").strip().upper()
    try:
        bkp_key = resolve_ops_key(os.environ, "BACKUP_ENCRYPTION_KEY", environment=eff_env)
        if args.mode == "check-restore" and eff_env == "PRODUCTION":
            ldg_key = resolve_ops_key(os.environ, "DELETION_LEDGER_HMAC_KEY", environment=eff_env)
            if bkp_key == ldg_key:
                raise ImproperlyConfigured("BACKUP_ENCRYPTION_KEY dan DELETION_LEDGER_HMAC_KEY harus berbeda.")
    except ImproperlyConfigured as exc:
        print(f"[CRYPTO-CONTRACT] BLOCKED (fail-closed): {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_cli_main())
