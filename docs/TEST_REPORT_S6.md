# Laporan Pengujian SIJARA — Tahap S6 (P06: Data Retention, Archive & Governance)

- **Versi:** `0.7.0`
- **Tanggal Uji:** `30/11/2026`
- **Lingkungan Uji Otomatis:** Linux 6.12, Python 3.11.2, Django 5.2.19, `pytest 9.2.0` (`config.settings.test`, SQLite in-memory).
- **Status Akhir:** **65/65 pengujian lulus (100%)** dalam `4.45s` — terdiri dari **60 tes regresi S1–S5** dan **5 suite komprehensif S6 (`tests/test_p06_s6_retention.py`)**.

---

## 1. Cakupan Uji S6 (`tests/test_p06_s6_retention.py`)

| Skenario Uji | Hasil | Cakupan Verifikasi |
|---|---|---|
| `test_p06_archive_aes256gcm_encryption_tamper_and_key_rotation` | Lulus | Pemisahan `ARCHIVE_ENCRYPTION_KEY` vs `NIK_ENCRYPTION_KEY`, enkripsi/dekripsi AES-256-GCM, penolakan *tampering* SHA-256 & tag AES-GCM, serta rotasi kunci berversi `ak1` → `ak2` |
| `test_p06_retention_date_classification_calendar_rollover_and_leap_year` | Lulus | Jendela 2 tahun kalender (`2026` & `2025` aktif, `<= 2024` kedaluwarsa), tahun kabisat (`2024-02-29`), serta tanggal kosong/tidak valid masuk `REVIEW_REQUIRED` |
| `test_p06_unresolved_case_archive_integrity_rotation_and_controlled_restoration` | Lulus | Pengarsipan idempoten kasus *unresolved* 2024, manifest non-sensitif bebas NIK/catatan klinis, pemisahan dari hitungan kasus aktif tanpa menutup kasus, rotasi kunci pada berkas tersimpan, inspeksi *read-only* `NAKES`, blokir `GURU`, serta restorasi khusus `PJ_KESWA`/`ADMIN` dengan anti-duplikasi |
| `test_p06_two_layer_purge_dry_run_legal_hold_corrupt_export_and_backup_reconciliation` | Lulus | Default `production_purge_approved=False`, blokir purge sebelum export/preview, blokir saat export korup/diubah di disk, perlindungan peserta multi-tahun (2024+2026) dan `LegalHold`, *dry-run* aman tanpa mengubah data, eksekusi purge simulasi terotorisasi + `DeletionManifest`, blokir purge ganda, serta `reconcile_backup_restoration` mencegah reintroduksi data terhapus |
| `test_p06_report_run_file_expiry_and_rbac_routes` | Lulus | Penghapusan otomatis berkas `ReportRun` sensitif (>7 hari) & non-sensitif (>90 hari) sambil mempertahankan metadata immutable + `LifecycleEvent`, serta uji HTTP RBAC `ADMIN` (`200`), `NAKES` (`200` arsip / `403` kebijakan), dan `GURU` (`403` semua rute retensi) |
| Regresi S1–S5 | 60/60 Lulus | Seluruh fitur S1, S2, S2.1, S3, S4, dan S5 tetap berfungsi utuh |

---

## 2. Catatan Kejujuran Lingkungan Uji

- Seluruh 65 tes otomatis di sandbox berjalan pada SQLite in-memory karena layanan PostgreSQL 16 tidak aktif di kontainer sandbox. Pengujian PostgreSQL 16 nyata tetap wajib dijalankan pada lingkungan lokal/Docker sebelum produksi.
- Tidak ada penghapusan data produksi yang dijalankan; `RetentionPolicy.production_purge_approved` tetap `False`.
