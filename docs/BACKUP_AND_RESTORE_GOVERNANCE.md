# Tata Kelola Backup Terenkripsi & Restorasi Terverifikasi — SIJARA `v0.8.1`

## 1. Standar Enkripsi Backup (`SIJARA_BKP_V1`)
- **Algoritma:** AES-256-GCM melalui `apps/retention/backup_crypto.py` (`cryptography`).
- **Kunci Terpisah:** Menggunakan `BACKUP_ENCRYPTION_KEY` (wajib terpisah dari `NIK_ENCRYPTION_KEY`, `ARCHIVE_ENCRYPTION_KEY`, dan `MFA_ENCRYPTION_KEY`).
- **Nonce & Autentikasi:** Nonce acak 96-bit (`os.urandom(12)`) unik pada setiap enkripsi; autentikasi tag GCM + SHA-256 luar & dalam wajib lolos sebelum dekripsi diterima.
- **Rotasi Kunci:** Mendukung `BACKUP_ENCRYPTION_KEY_ID` dan `BACKUP_ENCRYPTION_KEY_PREVIOUS` (`rotate_backup_envelope`).
- **Manifest Eksternal Non-Sensitif:** Berkas `*.manifest.json` mencatat metadata versi, `encryption_key_id`, dan checksum SHA-256 tanpa PII, tanpa NIK, tanpa narasi klinis, dan tanpa kunci enkripsi (`encryption_keys_excluded: true`).

## 2. Prosedur Backup (`deploy/scripts/backup.sh`)
```sh
SIJARA_ENVIRONMENT=STAGING \
DATABASE_URL="postgres://..." \
BACKUP_ENCRYPTION_KEY="..." \
PRIVATE_STORAGE_ROOT="/data/private_storage" \
sh deploy/scripts/backup.sh /path/to/backups
```
- Membundel `pg_dump --format=custom` dan `PRIVATE_STORAGE_ROOT` secara konsisten.
- Langsung memverifikasi paket terenkripsi sebelum selesai dan menghapus seluruh direktori sementara plaintext via `trap`.

## 3. Prosedur Restorasi Terisolasi (`deploy/scripts/restore.sh`)
```sh
SIJARA_ENVIRONMENT=STAGING \
DATABASE_URL="postgres://.../sijara_staging" \
BACKUP_ENCRYPTION_KEY="..." \
PRIVATE_STORAGE_ROOT="/data/staging_private" \
sh deploy/scripts/restore.sh /path/to/sijara_backup_*.sijara.bkp.enc /path/to/sijara_backup_*.manifest.json
```
- **Blokir Produksi Default:** Menolak `SIJARA_ENVIRONMENT=PRODUCTION` (exit code 2) kecuali operator secara eksplisit menyertakan `--allow-production-override` setelah verifikasi staging lulus.
- **Rekonsiliasi Otomatis:** Menjalankan `python3 -m django reconcile_deletions --apply` (mendukung `--external-deletion-manifest` untuk snapshot lama) agar data yang telah di-purge tidak pernah muncul kembali, diikuti `python3 -m django check`.
- **Fail-Closed:** Kegagalan SHA-256, tag AES-GCM, kunci salah, atau path traversal langsung menghentikan restorasi dan menghapus seluruh berkas sementara.
