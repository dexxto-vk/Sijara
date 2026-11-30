# Changelog — SIJARA

Seluruh perubahan bermakna pada repositori SIJARA dicatat secara kronologis pada dokumen ini.

---

## [0.3.0] — Tahap S2 (Penyelarasan P02: Database & Data Processing Engine) — 2026-11-30

### Added
- Model `ScreeningRecord` (penyimpanan respons mentah skrining, `consent_given`, `bnba_age_range`, `age_estimated`, `source`, `import_batch_code`) dan `ParticipantChangeLog` (riwayat perubahan profil per kolom).
- Halaman Detail Peserta (`/peserta/<uuid>/`) untuk edit profil, pencatatan riwayat pindah sekolah (`Enrollment` historis tanpa menimpa data lama), dan input manual pertemuan skrining baru.
- Halaman Pencarian & Filter Skrining (`/peserta/skrining/`) lintas periode, rentang tanggal `dd/mm/yyyy`, sekolah, kelas `1–12`, instrumen, dan sumber data.
- Halaman Pemetaan Kolom interaktif (`/import/<uuid>/mapping/`) dengan deteksi *multi-sheet* (menandai sheet ringkasan/rekap BNBA), saran mapping otomatis (*exact* + *fuzzy matching* dengan indikator persentase *confidence*), serta simpan/pakai ulang `ImportMappingTemplate`.
- Dukungan penuh format tanggal **`dd/mm/yyyy`** pada seluruh input form dan tampilan tabel/log.
- Dua berkas contoh 100% sintetis di `tests/fixtures/` (`sample_mmys_sintetis.csv`, `sample_multi_sheet_sintetis.xlsx`) dan suite uji `tests/test_p02_s2_acceptance.py`.
- Dokumentasi S2: `docs/DEVELOPMENT_REPORT_S2.md` dan `docs/TEST_REPORT_S2.md`.

### Changed
- `ReportingPeriod` diperluas mendukung tipe `MONTH`, `QUARTER`, `SEMESTER`, `YEAR`, `ACADEMIC_YEAR`, dan `CUSTOM`.
- `TargetSet` dan `TargetMember` diperluas dengan kolom `grade` (1–12), `academic_year`, dan `source_info`.
- `ImportBatch` dan `ImportRow` diperluas dengan klasifikasi pencocokan 4 tingkat (`EXACT_MATCH`, `HIGH_CONFIDENCE_POSSIBLE`, `UNCERTAIN`, `NEW`), pemisahan jumlah *warning* vs *error*, pembatalan staging (`CANCELLED`), serta pencatatan `rollback_reason` dan `rolled_back_by`.
- `find_duplicate_match` kini mengklasifikasikan kecocokan 4 tingkat tanpa pernah menggabungkan otomatis hanya karena nama sama, serta membedakan skrining ulang yang sah pada dataset `SCREENING_RESULTS`.

### Security
- Batas maksimal upload berkas `10 MB`, validasi ekstensi `.xlsx`/`.csv`, validasi magic header `PK` untuk `.xlsx`, parsing `openpyxl read_only=True, data_only=True` (tidak mengeksekusi formula/macro), dan pembersihan file sementara otomatis di blok `finally`.
- Pembatasan akses pencarian skrining di query database (`search_screenings`) agar peran `GURU` hanya melihat sekolahnya sendiri.

### Database
- Migrasi `participants.0003_participantchangelog_screeningrecord_and_more`.
- Migrasi `imports.0003_importbatch_available_sheets_and_more` dan `imports.0004_importrow_created_screening_importrow_match_level_and_more`.

---

## [0.2.0] — Tahap S1 (Penyelarasan P01: Foundation & Authentication) — 2026-11-30

### Added
- Batas struktur 14 modul Django sesuai P01: `core`, `accounts`, `schools`, `participants`, `targets`, `screening`, `imports`, `cases`, `documentation`, `analytics`, `reports`, `notifications`, `audit`, dan `archives`.
- 7 halaman otentikasi lengkap, *login throttling* HTTP `429`, Approval Center Admin lengkap, dan `seed_s1_demo` (opt-in `DEBUG=True`).

---

## [0.1.0] — Fondasi Awal S1 & Modul Awal S2 — 2026-11-30

### Added
- Struktur proyek Django 5.2 LTS, Custom UUID `User`, `School`/`SchoolAlias`/`SchoolMembership`, `Participant`/`Enrollment`/`TargetSet`, `AuditEvent`, dan 3 aset logo resmi.
