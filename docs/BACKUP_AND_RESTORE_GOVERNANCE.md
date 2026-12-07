# Tata Kelola Backup Terenkripsi & Restorasi Terverifikasi (`BACKUP_AND_RESTORE_GOVERNANCE.md`) — SIJARA `v1.0.0-rc.1`

## 1. Standar Enkripsi Backup (`SIJARA_BKP_V1`)
- **Algoritma:** AES-256-GCM melalui `apps/retention/backup_crypto.py` (`cryptography`).
- **Kunci Terpisah (Wajib Independen di Staging & Production):** Menggunakan `BACKUP_ENCRYPTION_KEY` yang terpisah dari `SECRET_KEY`, `SIJARA_MASTER_KEY`, dan `DELETION_LEDGER_HMAC_KEY`, divalidasi terpusat melalui `config/settings/crypto_keys.py`.
- **Cakupan Konsisten:** Membundel `database.dump` (`pg_dump --format=custom`), `private_storage.tar.gz` (`PRIVATE_STORAGE_ROOT`), dan `archives.tar.gz` (`ARCHIVE_ROOT`).
- **Rotasi Kunci:** Mendukung `BACKUP_ENCRYPTION_KEY_ID`, `BACKUP_ENCRYPTION_KEY_PREVIOUS`, dan `SIJARA_MASTER_KEY_PREVIOUS` (`rotate_crypto_keys --scope backups`).
- **Manifest Eksternal Non-Sensitif:** Mencatat versi aplikasi (`SIJARA_VERSION`), `schema_version`, `encryption_key_id`, dan checksum SHA-256 tanpa PII, tanpa NIK, tanpa narasi klinis, dan tanpa kunci (`encryption_keys_excluded: true`).

## 2. Prosedur Backup (`deploy/scripts/backup.sh`)
```sh
SIJARA_ENVIRONMENT=STAGING \
DATABASE_URL="postgres://..." \
BACKUP_ENCRYPTION_KEY="..." \
PRIVATE_STORAGE_ROOT="/data/private_storage" \
ARCHIVE_ROOT="/data/archives" \
sh deploy/scripts/backup.sh /path/to/backups
```

## 3. Prosedur Restorasi Terisolasi (`deploy/scripts/restore.sh`)
```sh
SIJARA_ENVIRONMENT=STAGING \
DATABASE_URL="postgres://.../sijara_staging" \
BACKUP_ENCRYPTION_KEY="..." \
DELETION_LEDGER_HMAC_KEY="..." \
PRIVATE_STORAGE_ROOT="/data/staging_private" \
ARCHIVE_ROOT="/data/staging_archives" \
sh deploy/scripts/restore.sh /path/bkp.sijara.bkp.enc /path/bkp.manifest.json \
  --confirm-destructive-restore \
  --expected-db-name sijara_staging \
  --expected-db-host 127.0.0.1 \
  --ledger-path /data/external_governance/deletion_ledger.jsonl \
  --checkpoint-path /data/external_governance/checkpoints/deletion_ledger.checkpoint.json
```
- **Blokir Produksi Default:** Menolak `SIJARA_ENVIRONMENT=PRODUCTION` kecuali menyertakan `--allow-production-override` + `--production-approval-file <approval.json>` bertanda tangan HMAC-SHA256.
- **Rekonsiliasi & Verifikasi Lampiran Terenkripsi:** Menjalankan `reconcile_deletions --apply --verify-attachments` pada staging terisolasi terlebih dahulu, memverifikasi autentikasi AES-GCM + anti-downgrade + SHA-256 plaintext setiap `CaseDocument` (`SIJARA_DOC_V1` maupun legacy sah) sebelum promosi ke target.
