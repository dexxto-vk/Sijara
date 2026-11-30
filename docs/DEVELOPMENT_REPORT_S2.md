# Laporan Penyelesaian Pengembangan — SIJARA Stage S2

**Tahap:** S2 — Database & Data Processing Engine (Penyelarasan P02)  
**Versi:** `0.3.0`  
**Tanggal:** 30 November 2026  
**Status Keseluruhan:** `READY FOR REVIEW` (seluruh fitur S2 terimplementasi & 21/21 `pytest` lulus; belum untuk produksi)

---

## A. Ringkasan Eksekutif
Tahap S2 memperluas repositori S1 menjadi sistem database terpusat dan mesin pemrosesan spreadsheet fleksibel (`Smart Import Engine`). Pembaruan utama mencakup pencatatan pertemuan skrining mentah (`ScreeningRecord` tanpa skoring MMYS penuh), pelacakan riwayat pindah sekolah dan perubahan profil (`ParticipantChangeLog`), periode pelaporan lengkap, deteksi *multi-sheet* Excel, pemetaan kolom otomatis (*exact* + *fuzzy matching* + skor *confidence* + template tersimpan), pencocokan peserta 4 tingkat, *rollback* transaksional dengan alasan wajib dan proteksi data klinis, pencarian/filter lintas periode, serta format tanggal **`dd/mm/yyyy`**.

## B. Matriks Implementasi Fitur (P02)

| Fitur | Fungsi yang Diharapkan | Implementasi Aktual | Status | Catatan |
| --- | --- | --- | --- | --- |
| Database Terpusat & Riwayat | Sekolah, Peserta (NIK opsional), Riwayat Sekolah, Sasaran Agregat/Individu, Periode, Skrining Mentah | Seluruh model aktif & terintegrasi di `schools`, `participants`, `imports` | COMPLETED | Kelas `1–12` tanpa sub-kelas |
| Smart Import Multi-Sheet | Deteksi multi-sheet, abaikan sheet rekap BNBA, pilih baris header / tanpa header | `inspect_workbook_sheets` + `parse_tabular_file` | COMPLETED | `openpyxl read_only=True, data_only=True` |
| Automatic Column Mapping | Saran exact + fuzzy + indikator confidence + simpan/reuse template | `suggest_column_mapping` + `/import/<id>/mapping/` + `ImportMappingTemplate` | COMPLETED | Dapat dikoreksi manual sebelum commit |
| Preview, Validasi & Error CSV | Pisahkan warning vs error, unduh baris gagal anti-formula-injection | `/import/<id>/` + `/import/<id>/gagal.csv` | COMPLETED | Data mentah `raw_data` tetap tersimpan |
| Matching 4 Tingkat & Repeat Screening | Exact, High Confidence, Uncertain, New; tanpa auto-merge nama; skrining ulang sah | `find_duplicate_match` + antrean `NEEDS_REVIEW` | COMPLETED | Skrining ulang menghasilkan `ScreeningRecord` baru |
| Batch Management & Rollback | Batch ID, hash, durasi, cancel staging, rollback + alasan & blokir dependensi | `commit_import_batch`, `cancel_import_batch`, `rollback_import_batch` | COMPLETED | Semua aksi tercatat di `AuditLog` |
| Input Manual & Edit Peserta | Tambah/edit peserta, pindah sekolah, sasaran, periode, catat skrining | `/peserta/`, `/peserta/<id>/`, `/peserta/sasaran/` | COMPLETED | Format tanggal `dd/mm/yyyy` |
| Search & Filter Terpadu | Cari nama/ID/NIK/NISN/sekolah/kelas/kelurahan/usia/periode/rentang tanggal | `search_participants`, `search_screenings`, `/peserta/skrining/` | COMPLETED | Dibatasi RBAC & sekolah |
| Pemrosesan Latar Belakang Worker | Antrean worker terpisah untuk file sangat besar | Pemrosesan streaming efisien batas 10 MB sinkron | PARTIALLY COMPLETED | Worker DB asinkron penuh dijadwalkan pada S6 |

## C. Perubahan Database & Migrasi
- `participants/migrations/0003_participantchangelog_screeningrecord_and_more.py`: menambah `ParticipantChangeLog`, `ScreeningRecord`, tipe `ReportingPeriod`, serta kolom pelacakan sumber & kelas pada `TargetSet`/`TargetMember`.
- `imports/migrations/0003_importbatch_available_sheets_and_more.py` & `0004_...`: menambah `available_sheets`, `detected_headers`, `mapping_confidence`, `period`, `processing_ms`, `rollback_reason`, `rolled_back_by`, `match_level`, dan `created_screening`.

## D. Tinjauan Keamanan S2
- Upload dibatasi maksimal **10 MB**, ekstensi `.xlsx`/`.csv`, validasi *magic bytes* `PK` untuk `.xlsx`, tidak pernah mengeksekusi formula/macro, dan file sementara selalu dihapus di `finally`.
- Export CSV baris gagal menerapkan `sanitize_csv_cell` (`'` prefix untuk `=`, `+`, `-`, `@`).
- Peran `GURU` diblokir (`403`) pada seluruh rute `/peserta/`, `/peserta/sasaran/`, `/peserta/skrining/`, dan `/import/`.
