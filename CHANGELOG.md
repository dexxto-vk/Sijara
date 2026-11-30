# Changelog — SIJARA

Seluruh perubahan bermakna pada repositori SIJARA dicatat secara kronologis pada dokumen ini.

---

## [0.7.0] — Tahap S6 (Data Retention, Archive & Governance Engine — P06) — 2026-11-30

### Added
- **Modul `apps/retention` (Retensi 2 Tahun Kalender, Arsip Terenkripsi AES-256-GCM & Tata Kelola):**
  - **Enkripsi Arsip Terpisah (`apps/retention/crypto.py`):** AES-256-GCM menggunakan variabel lingkungan khusus **`ARCHIVE_ENCRYPTION_KEY`** (terpisah dari `NIK_ENCRYPTION_KEY`), amplop berversi (`SIJARA_ARC_V1`), dukungan rotasi kunci (`ARCHIVE_ENCRYPTION_KEY_ID`, `ARCHIVE_ENCRYPTION_KEY_PREVIOUS`), serta verifikasi integritas ganda (SHA-256 terenkripsi + tag autentikasi AES-GCM + SHA-256 paket *plaintext*).
  - **Model Tata Kelola (`apps/retention/models.py`):** `RetentionPolicy` (`production_purge_approved=False` default), `LegalHold` (`HOLD-00001`), `RetentionBatch` (`RET-00001`), `RetentionExport` (`EXP-00001`), `ArchiveRecord` (`ARC-00001` dengan `non_sensitive_manifest` tanpa NIK/narasi klinis), `LifecycleEvent` (append-only immutable), dan `DeletionManifest` (`DEL-00001`).
  - **Engine Eligibilitas Berbasis Dependensi (`policies.py`):** Jendela 2 tahun kalender (tahun berjalan + 1 tahun sebelumnya), tanggal kosong/tidak valid masuk `REVIEW_REQUIRED` (tidak pernah kedaluwarsa diam-diam), serta melindungi peserta multi-tahun agar tidak ikut terhapus bila masih memiliki skrining aktif.
  - **Pengarsipan Otomatis Kasus Belum Selesai (`archive_services.py`):** Kasus *unresolved* kedaluwarsa diarsipkan utuh ke `PRIVATE_STORAGE_ROOT/archives/` dalam status *read-only* (`FollowUpCase.is_archived=True`, tidak menutup kasus, tidak muncul di hitungan kasus aktif biasa). Restorasi dibatasi khusus **`ADMIN` & `PJ_KESWA`** dengan alasan wajib, menjaga `Case ID` & `Screening ID` asli, dan mencegah duplikasi; `NAKES` bersifat *read-only* dan `GURU` diblokir (`HTTP 403`).
  - **Purge 2-Lapis & Dry-Run (`purge_services.py`):** Membutuhkan `Purge Preview` + *fingerprint* SHA-256 kandidat, otorisasi eksplisit **`ADMIN`** + justifikasi tertulis, export `EXPORT_COMPLETED` terverifikasi SHA-256, nol kasus *unresolved* belum diarsipkan, dan nol *LegalHold*; catatan yang berubah setelah preview otomatis dikecualikan; `production_purge_approved=False` mengunci purge produksi secara default.
  - **Retensi Berkas `ReportRun` P05 & Rekonsiliasi Backup:** Berkas fisik laporan sensitif dihapus otomatis setelah **7 hari** dan non-sensitif setelah **90 hari** (dihitung dari `created_at`, tidak direset oleh unduhan) sambil menjaga metadata `ReportRun` immutable & mencatat `LifecycleEvent` + `DeletionManifest` untuk rekonsiliasi restorasi backup (`reconcile_backup_restoration`).
  - **UI Bahasa Indonesia:** `/retensi/dashboard/`, `/retensi/arsip/`, `/retensi/arsip/<id>/unduh/`, dan `/retensi/kebijakan/` + 3 *screenshot* PNG (`docs/screenshots_s6/`).
  - **Suite Uji & Dokumentasi Tata Kelola:** `tests/test_p06_s6_retention.py` (total **65/65 `pytest` lulus**), benchmark rollover sintetis, dokumentasi Backup/Restore, Kebijakan Tata Kelola Data, dan Checklist Kesiapan Produksi.

### Database
- Migrasi baru: `retention.0001_initial`, `cases.0002_followupcase_archived_at_followupcase_is_archived`.

---

## [0.6.0] — Tahap S5 (Analytics, Dashboard & Reporting Engine — P05) — 2026-11-30
- Modul `apps/analytics`, 3 opsi denominator cakupan, supresi `n < 5` + complementary suppression di backend Portal Guru, Report Builder lintas instrumen, `ReportRun` immutable (`RPT-00001`), dan Chart.js 4.4.7 lokal (**60/60 `pytest` lulus**).

## [0.5.0] — Tahap S4 (Case Tracking & Documentation Management — P04) — 2026-11-30
- Modul `apps/cases`, `apps/documentation`, `apps/notifications`, 11 halaman UI, lampiran privat Pillow+`pypdf`, salinan sekolah tersanitasi terpisah, dan export kasus terkontrol (**55/55 `pytest` lulus**).

## [0.4.0] — Tahap S3 (Clinical Scoring Engine MMYS 10–18 Tahun — P03) — 2026-11-30
- Modul `apps/screening`, 8+8 pola MMYS, indikator risiko `Q7–Q11`, lifecycle algoritma 5 tahap + immutability (**51/51 `pytest` lulus**).
