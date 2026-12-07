# Laporan Pengujian SIJARA — Tahap S5 (P05: Analytics, Dashboard & Reporting Engine)

- **Versi:** `0.6.0`
- **Tanggal Uji:** `30/11/2026`
- **Lingkungan Uji Otomatis:** Linux 6.12, Python 3.11.2, Django 5.2.19, `pytest 9.2.0` (`config.settings.test`, SQLite in-memory).
- **Status Akhir:** **60/60 pengujian lulus (100%)** — terdiri dari **55 tes regresi S1–S4** dan **5 suite komprehensif S5 (`tests/test_p05_s5_analytics.py`)**.

---

## 1. Cakupan Uji S5 (`tests/test_p05_s5_analytics.py`)

| Skenario Uji | Hasil | Cakupan Verifikasi |
|---|---|---|
| `test_p05_small_group_and_complementary_suppression` | Lulus | Nilai `0` tetap `0`, `1–4` disamarkan (`<5 (disamarkan demi privasi)`, `chart_value=None`), dan *complementary suppression* menyamarkan sel non-nol terkecil kedua saat hanya 1 sel yang terkena supresi primer |
| `test_p05_coverage_three_denominator_modes_over_100_and_missing` | Lulus | 3 mode denominator (tidak pernah menjumlahkan individual+agregat), cakupan `150.0%` & `125.0%` tidak dipotong + lencana *"Perlu rekonsiliasi data sasaran."*, sekolah tanpa target menampilkan *"Data sasaran belum tersedia."*, anti double-counting skrining ulang, dan perbandingan periode |
| `test_p05_instrument_agnostic_comparability_risk_cases_and_data_quality` | Lulus | Peringatan ketidakkompatibelan 2 versi algoritma, kolom pertanyaan dinamis instrumen non-MMYS (`PHQ_4`), `Q7–Q11` membedakan peserta unik vs catatan skrining, blokir `GURU` pada analitik risiko, analitik kasus/rujukan, dan NIK opsional pada kualitas data |
| `test_p05_report_runs_csv_xlsx_pdf_immutability_rbac_and_teacher_dashboard` | Lulus | CRUD template + blokir kolom sensitif untuk `NAKES`, pembuatan `ReportRun` `CSV`/`XLSX`/`PDF` dengan label `"DATA SIMULASI — BUKAN DATA OPERASIONAL."`, immutability `ReportRun`, proteksi injeksi formula, unduh privat `/analitik/laporan/<id>/unduh/` (`200` vs `403`), serta Dashboard Guru dengan Chart.js lokal & supresi backend |
| `test_p05_synthetic_performance_benchmark` | Lulus | Agregasi & export CSV 150 peserta sintetis selesai jauh di bawah batas 2 detik |
| Regresi S1–S4 | 55/55 Lulus | Seluruh fitur S1, S2, S2.1, S3, dan S4 tetap berfungsi utuh |

---

## 2. Catatan Lingkungan Uji

- Seluruh 60 tes otomatis di sandbox dijalankan pada SQLite in-memory karena layanan PostgreSQL 16 tidak aktif di kontainer sandbox. Pengujian pada PostgreSQL 16 nyata tetap direkomendasikan di lingkungan lokal/Docker.
- *Screenshot* 4 halaman S5 (`docs/screenshots_s5/*.png`) dirender dari HTML Django autentik dengan data sintetis menggunakan `WeasyPrint` + `pdftoppm`.
