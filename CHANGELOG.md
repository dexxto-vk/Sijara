# Changelog — SIJARA

Seluruh perubahan bermakna pada repositori SIJARA dicatat secara kronologis pada dokumen ini.

---

## [0.6.0] — Tahap S5 (Analytics, Dashboard & Reporting Engine — P05) — 2026-11-30

### Added
- **Modul `apps/analytics` (Analitik Terpadu, Report Builder Lintas Instrumen & Export Privat):**
  - Model `ReportTemplate` (simpan/duplikat/hapus template beraudit) dan **`ReportRun` immutable** (`RPT-00001` via `IdSequence`) lengkap dengan metadata reproduksibilitas (nama, dataset, filter, kolom, periode, sumber denominator, versi algoritma, jumlah baris, format, SHA-256 checksum, status, pembuat, dan jumlah unduhan).
  - **Engine Cakupan Skrining (`aggregations.py`):** Mendukung 3 opsi denominator eksplisit (`Prioritas Individual fallback Agregat per sekolah`, `Hanya Sasaran Individual`, `Hanya Sasaran Agregat`) tanpa pernah menjumlahkan sasaran individual + agregat; menampilkan *"Data sasaran belum tersedia."* bila kosong dan angka aktual + *"Perlu rekonsiliasi data sasaran."* (tidak pernah dipotong ke 100%) bila numerator melebihi denominator; serta perbandingan antar periode pelaporan.
  - **Proteksi Kelompok Kecil (`n < 5`) + Complementary Suppression di Backend:** Diterapkan pada `apply_teacher_cell_suppression` untuk seluruh analitik Portal Guru (0 tampil `0`, `1–4` tampil `"<5 (disamarkan demi privasi)"` dengan `chart_value=null`, dan jika tepat satu sel disamarkan, sel non-nol terkecil lainnya ikut disamarkan sebagai proteksi komplementer terhadap pengurangan/persentase).
  - **Analitik Skrining Lintas Instrumen:** Memisahkan denominator valid lengkap dari `INCOMPLETE`/`INVALID`, mendeteksi ketidakkompatibelan antar versi algoritma (*comparability warning*), dan mengambil definisi pertanyaan secara dinamis dari `Instrument`/`AlgorithmVersion` (kompatibel untuk MMYS, PHQ-4, SRQ-20, EPDS).
  - **Analitik Risiko `Q7–Q11` & Kasus/Rujukan & Kualitas Data:** Memisahkan jumlah peserta unik vs catatan skrining pada `Q7–Q11` (diblokir untuk `GURU`), integrasi metrik kasus/tindak lanjut/rujukan, serta Dashboard Kualitas Data dengan penanda eksplisit bahwa NIK bersifat opsional (bukan error).
  - **Export Center (`CSV`, `XLSX`, `PDF`) & Unduh Privat (`/analitik/laporan/<id>/unduh/`):** Menyimpan arsip snapshot di `PRIVATE_STORAGE_ROOT/reports/`, mencantumkan label wajib `"DATA SIMULASI — BUKAN DATA OPERASIONAL."` selama mode simulasi, menerapkan RBAC P04 + justifikasi sensitif wajib + proteksi injeksi formula.
  - **Chart.js Lokal Terpin (`static/vendor/chartjs/chart.umd.min.js`, v4.4.7):** Grafik 2D responsif tanpa CDN eksternal, didampingi tabel data paralel pada setiap kartu visual.
  - **Optimasi Performa & Suite Uji S5:** Optimasi N+1 query pada Report Builder menurunkan export 600 baris dari 624 query (518 ms) menjadi **15–16 SQL query (66–125 ms)**; total **60/60 `pytest` lulus**; 4 *screenshot* halaman S5 (`docs/screenshots_s5/`).

### Database
- Migrasi baru: `analytics.0001_initial`.

---

## [0.5.0] — Tahap S4 (Case Tracking & Documentation Management — P04) — 2026-11-30
- Modul `apps/cases`, `apps/documentation`, dan `apps/notifications`, 11 halaman UI, lampiran privat Pillow+`pypdf`, salinan sekolah tersanitasi terpisah, dan export kasus terkontrol (**55/55 `pytest` lulus**).

## [0.4.0] — Tahap S3 (Clinical Scoring Engine MMYS 10–18 Tahun — P03) — 2026-11-30
- Modul `apps/screening`, 8+8 pola MMYS, indikator risiko independen `Q7–Q11`, lifecycle algoritma 5 tahap + immutability, banner simulasi, dan isolasi ketat Portal Guru (**51/51 `pytest` lulus**).

## [0.3.1] — Tahap S2.1 (Audit Keamanan, Verifikasi & Hardening P02.1) — 2026-11-30
- Enkripsi NIK AES-256-GCM berversi + rotasi kunci, `ImportBatchEffect` rollback atomik, `IdSequence`, import `SCHOOLS`/`INDIVIDUAL_TARGETS`, `consent_status` eksplisit, dan `pg_trgm` (**29/29 `pytest` lulus**).
