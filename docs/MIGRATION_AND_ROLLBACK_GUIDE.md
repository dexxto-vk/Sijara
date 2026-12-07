# Panduan Migrasi Skema & Rollback Deployment (`MIGRATION_AND_ROLLBACK_GUIDE.md`)

## 1. Jalur Upgrade yang Didukung

- Instalasi baru dari basis data PostgreSQL 16 kosong (`python manage.py migrate`).
- Upgrade in-place dari `v0.8.2` → `P07.3-R4` → `v0.9.0` → `v1.0.0-rc.1`:
  - Seluruh migrasi baru (`documentation.0002`, `screening.0002`, `imports.0007`, `cases.0003`) bersifat **aditif** (menambah kolom dengan nilai default aman dan menambah *unique constraint* `uq_case_source_screening_episode`).
  - Lampiran legacy pra-`v0.9.0` (`is_encrypted=False`) tetap terbaca dan terverifikasi oleh `verify_stored_case_document()`, serta dapat ditingkatkan ke enkripsi `SIJARA_DOC_V1` menggunakan `python manage.py rotate_crypto_keys --scope documents`.
  - Arsip legacy di `PRIVATE_STORAGE_ROOT/archives/` tetap terbaca oleh `resolve_archive_file_path()` saat arsip baru disimpan di `ARCHIVE_ROOT`.

## 2. Prosedur Upgrade Aman di Staging & Produksi

1. Jalankan backup penuh sebelum upgrade: `sh deploy/scripts/backup.sh /path/pre_upgrade_backups`.
2. Verifikasi data sebelum migrasi constraint (khususnya memastikan tidak ada duplikat `(source_screening_id, episode_number)` pada `cases_followupcase`).
3. Jalankan `python manage.py migrate --noinput` dan `python manage.py check --deploy --fail-level WARNING`.
4. Jalankan `python manage.py audit_consent_and_age_records --json` (read-only) untuk memetakan catatan historis yang perlu peninjauan persetujuan/usia.
5. Verifikasi `python manage.py reconcile_deletions --verify-attachments` dan `GET /healthz/ready/`.

## 3. Prosedur Rollback Deployment & Migrasi

- **Rollback Kode (Migrasi Aditif Aman):** Hentikan container baru, jalankan kembali image tag versi sebelumnya jika migrasi hanya menambah kolom nullable/default.
- **Rollback Migrasi Destruktif / Gagal:** **Jangan** menjalankan `migrate <app> zero` di produksi. Gunakan snapshot terenkripsi pra-upgrade melalui `deploy/scripts/restore.sh` (teruji terlebih dahulu di Staging).
