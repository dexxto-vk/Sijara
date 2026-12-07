# Laporan Pengembangan SIJARA — Tahap S6 (P06: Data Retention, Archive & Governance Engine)

- **Versi:** `0.7.0`
- **Tanggal:** `30/11/2026`
- **Basis Sebelumnya:** Tahap S5 (`v0.6.0`, 60/60 `pytest` lulus)
- **Lingkup:** Kebijakan retensi 2 tahun kalender, enkripsi arsip AES-256-GCM terpisah (`ARCHIVE_ENCRYPTION_KEY`), pengarsipan otomatis kasus *unresolved*, export manifest terverifikasi SHA-256, purge 2-lapis + *dry-run*, restorasi terkontrol, retensi file `ReportRun` (7/90 hari), dan rekonsiliasi backup.

---

## 1. Realisasi 4 Keputusan Mengikat Pemilik Proyek

1. **Enkripsi Arsip Saat Disimpan (`apps/retention/crypto.py`):**
   - Menggunakan AES-256-GCM dengan variabel lingkungan terpisah **`ARCHIVE_ENCRYPTION_KEY`** (tidak pernah berbagi kunci dengan `NIK_ENCRYPTION_KEY`).
   - Mendukung amplop berversi (`SIJARA_ARC_V1`) dan rotasi kunci (`rotate_archive_envelope` & `rotate_archive_record_key`).
   - Verifikasi integritas 3-lapis sebelum isi diterima: SHA-256 amplop terenkripsi + tag autentikasi AES-GCM + SHA-256 paket *plaintext*. `non_sensitive_manifest` di database bebas NIK dan narasi klinis.
2. **Otorisasi Purge 2-Lapis (`apps/retention/purge_services.py`):**
   - `RetentionPolicy.production_purge_approved = False` secara default (mengunci penghapusan produksi hingga persetujuan formal).
   - Setiap purge wajib melewati `generate_purge_preview` (menyimpan *snapshot* & *fingerprint* SHA-256 kandidat), otorisasi **`ADMIN`**, justifikasi tertulis, export berstatus `EXPORT_COMPLETED` yang lolos verifikasi SHA-256 ulang, nol kasus *unresolved* belum diarsipkan, nol *LegalHold*, dan revalidasi kandidat (catatan yang berubah setelah preview otomatis dikecualikan). Mode *dry-run* tidak pernah mengubah/menghapus data.
3. **Kewenangan Restorasi Arsip (`apps/retention/archive_services.py`):**
   - Hanya **`ADMIN`** dan **`PJ_KESWA`** yang dapat merestorasi arsip klinis (wajib alasan tertulis, menjaga `Case ID`, `Screening ID`, versi algoritma, dan riwayat tindak lanjut asli; mencegah duplikasi restorasi). `NAKES` hanya dapat mencari & memeriksa secara *read-only*; `GURU` diblokir total (`HTTP 403`).
4. **Retensi Berkas `ReportRun` P05 (`purge_expired_report_run_files`):**
   - Default dapat dikonfigurasi: **7 hari** untuk berkas laporan sensitif dan **90 hari** untuk berkas non-sensitif, dihitung ketat dari `created_at` (unduhan berulang tidak pernah mereset masa berlaku).
   - Berkas fisik dihapus aman dari `PRIVATE_STORAGE_ROOT/reports/`, metadata `ReportRun` immutable tetap dipertahankan, dan setiap penghapusan dicatat pada `LifecycleEvent` (append-only) serta `DeletionManifest` (`DEL-00001`) untuk rekonsiliasi backup.

---

## 2. Halaman UI & Screenshot Implementasi

- `/retensi/dashboard/` — Dashboard Retensi & Batch Lifecycle (`docs/screenshots_s6/01_retention_dashboard.png`)
- `/retensi/arsip/` — Manajer Arsip Terenkripsi & Restorasi (`docs/screenshots_s6/02_archive_manager.png`)
- `/retensi/arsip/<id>/unduh/` — Endpoint Unduh Arsip Privat Terotorisasi
- `/retensi/kebijakan/` — Konfigurasi Kebijakan Retensi & Legal Hold khusus Admin (`docs/screenshots_s6/03_retention_policy.png`)
