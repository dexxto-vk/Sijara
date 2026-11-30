# Dokumen Serah Terima Tahap Berikutnya (`NEXT_STAGE_HANDOVER.md`)

**Dari Tahap:** S2 — Database & Data Processing Engine (`v0.3.0`)  
**Menuju Tahap:** S3 — Clinical Scoring Engine  
**Prinsip Utama:** Lanjutkan langsung di atas repositori `sijara/` yang ada; **jangan bangun ulang dari nol**.

---

## 1. Keadaan Proyek Saat Ini
- Fondasi S1 (`accounts`, `schools`, `audit`, 7 halaman auth, RBAC) dan mesin data S2 (`participants`, `imports`, format tanggal `dd/mm/yyyy`, kelas `1–12` tanpa sub-kelas, `ScreeningRecord` mentah, *Smart Import Engine* multi-sheet, *rollback* aman) telah terintegrasi dan lulus **21/21 `pytest`**.
- Database default mulai **bersih (kosong)**; sampel sintetis tersedia di `tests/fixtures/` dan `manage.py seed_s1_demo` (hanya `DEBUG=True`).

## 2. Titik Sambung untuk Stage S3 (`apps/screening/`)
- **`apps/screening/`** perlu menambahkan model `Instrument`, `InstrumentVersion` (immutable setelah aktif, hanya `ADMIN`), `ScreeningResult` (kode kanonik `NORMAL`/`RINGAN`/`BERAT`/`INCOMPLETE` terpisah domain Ansietas & Depresi), dan `RiskFlag` (Q7–Q11 independen).
- Hubungkan `record_screening_encounter` di `apps/participants/services.py` dan `commit_import_batch` di `apps/imports/services.py` agar otomatis memanggil service skoring `apps/screening/` saat S3 aktif.
- Aktifkan tampilan hasil skrining dan indikator risiko *read-only* di 4 rute Portal Guru (`/guru/hasil-skrining/`, `/guru/indikator-risiko/`) dengan proyeksi kolom aman tanpa NIK/alamat/catatan klinis rahasia.
