# Laporan Pengujian Otomatis — SIJARA Stage S2

**Tanggal Eksekusi:** 30 November 2026  
**Status Ringkas:** **21 LULUS / 0 GAGAL / 0 DILEWATI** (`pytest -vv`) · `manage.py check` **0 isu**

---

## A. Lingkungan Pengujian
- **OS:** Linux `6.12.105+ x86_64` · **Python:** `3.11.2` · **Django:** `5.2.19` · **DB Uji:** SQLite in-memory (`config.settings.test`)

## B. Ringkasan Skenario Baru P02 (`tests/test_p02_s2_acceptance.py`)

| Test Case | Cakupan Uji | Hasil | Status |
| --- | --- | --- | --- |
| `test_parse_flexible_date_ddmmyyyy` | Parsing `dd/mm/yyyy` valid (`30/11/2026`) & penolakan tanggal tidak sah (`31/02/2026`) | Lulus | TESTED SUCCESSFULLY |
| `test_p02_school_transfer_and_profile_changelog_preserve_history` | Edit NIK/alamat tercatat di `ParticipantChangeLog`; pindah sekolah mempertahankan riwayat lama | Lulus | TESTED SUCCESSFULLY |
| `test_p02_multisheet_screening_import_repeat_screening_and_rollback` | Deteksi sheet Dashboard vs raw, header baris 2, confidence mapping, simpan template, skrining ulang sah, rollback dengan alasan | Lulus | TESTED SUCCESSFULLY |
| `test_p02_malformed_file_and_cancel_staging` | Penolakan `.xlsx` rusak & ekstensi `.exe`, pembatalan staging | Lulus | TESTED SUCCESSFULLY |
| `test_p02_search_screenings_respects_school_isolation` | Pencarian skrining terisolasi per sekolah untuk Guru & blokir HTTP 403 rute staf | Lulus | TESTED SUCCESSFULLY |

Seluruh 16 tes dari tahap S1/fondasi sebelumnya juga dijalankan ulang (regresi) dan lulus 100% (total **21 passed in 1.34s**).

## C. Uji yang Belum Dijalankan
- Uji migrasi & indeks `pg_trgm` langsung pada **PostgreSQL 16** (daemon PostgreSQL tidak aktif di VM).
- Uji visual browser untuk halaman baru S2 (`/peserta/<id>/`, `/peserta/skrining/`, `/import/<id>/mapping/`).
