# Laporan Migrasi Skema & Kunci Kriptografi — SIJARA `v0.8.1`

**Migrasi Baru:** `apps/accounts/migrations/0004_mfadevice_pending_created_at_and_more.py`  
**Kompatibilitas:** Backward-compatible (non-destruktif; aman untuk data pengguna & perangkat MFA yang sudah ada).

## Perubahan Skema Database
1. **`accounts_user`**
   - `session_version` (`PositiveIntegerField`, default `1`): versi sesi per-pengguna untuk invalidasi selektif tanpa menghapus seluruh tabel `django_session`.
   - `mfa_session_invalidated_at` (`DateTimeField`, nullable, default `None`): stempel waktu invalidasi sesi MFA per-pengguna saat admin melakukan reset MFA.
2. **`accounts_mfadevice`**
   - `pending_secret_encrypted` (`TextField`, blank, default `""`): isolasi secret TOTP AES-256-GCM selama proses pendaftaran/re-enrollment sebelum diverifikasi OTP.
   - `pending_key_id` (`CharField(max_length=32)`, blank, default `""`): ID kunci enkripsi untuk secret pending.
   - `pending_created_at` (`DateTimeField`, nullable, default `None`): waktu mulai pending enrollment.

## Variabel Lingkungan Baru (`staging` & `production`)
- `BACKUP_ENCRYPTION_KEY` (**wajib** pada `staging` & `production`, harus berbeda dari `NIK_ENCRYPTION_KEY`, `ARCHIVE_ENCRYPTION_KEY`, dan `MFA_ENCRYPTION_KEY`).
- `BACKUP_ENCRYPTION_KEY_ID` (default: `bk1`).
- `BACKUP_ENCRYPTION_KEY_PREVIOUS` (opsional, format `kid:secret`, untuk rotasi kunci backup).

## Verifikasi Migrasi
- `python -m django makemigrations --check --dry-run`: **No changes detected**.
- Diterapkan dan diverifikasi pada **SQLite** maupun **PostgreSQL 15.20** tanpa error.
- Rollback aman: `python -m django migrate accounts 0003` (tidak memengaruhi data skrining, kasus, atau retensi).
