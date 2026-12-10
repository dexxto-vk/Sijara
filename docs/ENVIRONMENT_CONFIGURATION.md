# Konfigurasi Environment SIJARA (`ENVIRONMENT_CONFIGURATION.md`)

Seluruh konfigurasi sensitif dibaca dari variabel lingkungan (`.env` atau Secret Manager) dan **tidak pernah** dimasukkan ke Git atau image Docker.

## 1. Profil Pengaturan Django

| Profil | `DJANGO_SETTINGS_MODULE` | `SIJARA_ENVIRONMENT` | `DEBUG` | MFA Privileged | Django Admin Default |
|---|---|---|---|---|---|
| Lokal | `config.settings.local` | `LOCAL` | `True` | `False` | Aktif |
| Simulasi | `config.settings.simulation` | `SIMULATION` | `False` | `False` | Aktif |
| Staging | `config.settings.staging` | `STAGING` | `False` | `True` (Wajib) | Nonaktif (`False`) |
| Production | `config.settings.production` | `PRODUCTION` | `False` | `True` (Wajib) | Nonaktif (`False`) |
| Test | `config.settings.test` | `TEST` | `False` | `False` | Aktif |

## 2. Kontrak Kunci Kriptografi (4 Rahasia Independen di Staging & Production)

Modul terpadu `config/settings/crypto_keys.py` digunakan seragam oleh Django, *management commands*, `apps.retention.backup_crypto`, `deploy/scripts/backup.sh`, dan `deploy/scripts/restore.sh`:

1. **`SECRET_KEY`** (≥ 50 karakter acak): tanda tangan sesi & CSRF Django.
2. **`SIJARA_MASTER_KEY`** (≥ 32 karakter acak): menurunkan 4 sub-kunci aplikasi secara deterministik melalui RFC 5869 HKDF-SHA256 (`NIK_ENCRYPTION_KEY`, `NIK_HASH_PEPPER`, `ARCHIVE_ENCRYPTION_KEY`, `MFA_ENCRYPTION_KEY`) — atau operator dapat mengisi seluruh kunci per-domain secara eksplisit (override).
3. **`BACKUP_ENCRYPTION_KEY`**: **wajib independen** dari `SIJARA_MASTER_KEY` dan `SECRET_KEY` pada `STAGING`/`PRODUCTION`.
4. **`DELETION_LEDGER_HMAC_KEY`**: **wajib independen** dari `SIJARA_MASTER_KEY`, `SECRET_KEY`, dan `BACKUP_ENCRYPTION_KEY` pada `STAGING`/`PRODUCTION`.

> **Migrasi dari `v0.9.0`:** Jika instalasi lama hanya menyetel `SIJARA_MASTER_KEY`, setel `SIJARA_ALLOW_DERIVED_OPS_KEYS=true` sementara saat merotasi backup & ledger ke kunci independen baru, lalu kembalikan ke `false`.

## 3. Variabel Penyimpanan, Worker, dan Monitoring

- `PRIVATE_STORAGE_ROOT=/data/private_storage` — dokumen kasus & berkas `ReportRun`.
- `ARCHIVE_ROOT=/data/archives` — arsip kasus *unresolved* (`SIJARA_ARC_V1`).
- `DELETION_LEDGER_DIR=/data/external_governance` — ledger eksternal, checkpoint, heartbeat worker.
- `IMPORT_ASYNC_ROW_THRESHOLD=500` — ambang *commit* asinkron via `ImportJob`.
- `IMPORT_ASYNC_STAGING_BYTES=1048576` (1 MB) — ambang *staging* berkas besar asinkron di worker.
- `HEALTH_DIAGNOSTICS_TOKEN` — token rahasia untuk mengakses `/healthz/ready/` dari sistem monitoring internal.
- `ENABLE_DJANGO_ADMIN=false` — menonaktifkan rute `/django-admin/` pada `STAGING`/`PRODUCTION`.
