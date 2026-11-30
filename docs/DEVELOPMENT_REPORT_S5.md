# Laporan Pengembangan SIJARA — Tahap S5 (P05: Analytics, Dashboard & Reporting Engine)

- **Versi:** `0.6.0`
- **Tanggal:** `30/11/2026`
- **Basis Sebelumnya:** Tahap S4 (`v0.5.0`, 55/55 `pytest` lulus)
- **Lingkup:** Engine Analitik ORM terpusat (`apps/analytics`), 3 opsi denominator cakupan, proteksi kelompok kecil `n < 5` + complementary suppression di backend Portal Guru, Report Builder lintas instrumen, `ReportRun` immutable (`RPT-00001`), Export Center `CSV`/`XLSX`/`PDF` privat, dan grafik 2D Chart.js 4.4.7 lokal.

---

## 1. Realisasi 4 Keputusan Mengikat Pemilik Proyek

1. **Small-Group Suppression (`n < 5`) + Complementary Suppression di Backend (`apps/analytics/aggregations.py`):**
   - `0` tetap tampil `0`; `1–4` tampil `"<5 (disamarkan demi privasi)"` dengan `chart_value=None`; `>= 5` tampil nilai aktual.
   - Jika tepat satu sel dalam distribusi saling lepas berada pada rentang `1–4`, fungsi `apply_teacher_cell_suppression` otomatis turut menyamarkan sel non-nol terkecil lainnya (*complementary suppression*) serta menyembunyikan persentase eksak agar nilai tersembunyi tidak dapat direkonstruksi lewat pengurangan total.
   - Diterapkan seragam di backend untuk tabel, JSON grafik Chart.js, maupun selector Portal Guru.
2. **3 Opsi Denominator Cakupan Skrining (`compute_screening_coverage`):**
   - **A. Prioritas Individual (fallback Agregat per sekolah):** Memilih `TargetMember` valid per `(sekolah, periode)` bila tersedia, atau jatuh ke `TargetSet` agregat — **tidak pernah menjumlahkan keduanya**.
   - **B. Hanya Sasaran Individual (`TargetMember`)** dan **C. Hanya Sasaran Agregat**.
   - Sumber denominator aktual selalu ditampilkan; jika kosong tampil *"Data sasaran belum tersedia."*; jika cakupan `> 100%` ditampilkan angka aktual beserta *"Perlu rekonsiliasi data sasaran."* (tidak pernah dipotong ke 100%).
3. **`ReportRun` Immutable & Export Privat (`apps/analytics/models.py`, `export_services.py`):**
   - Setiap laporan terekam permanen dengan ID berurutan `RPT-00001`, menyimpan seluruh metadata, versi algoritma, jumlah baris, dan SHA-256 checksum; mutasi setelah `GENERATED`/`DOWNLOADED` ditolak pada `save()`.
   - Selama mode simulasi aktif, seluruh halaman analitik serta berkas `CSV`, `XLSX`, dan `PDF` mencantumkan label **`"DATA SIMULASI — BUKAN DATA OPERASIONAL."`**.
   - Unduhan hanya dilayani via `/analitik/laporan/<id>/unduh/` dari `PRIVATE_STORAGE_ROOT/reports/` dengan RBAC P04 dan justifikasi wajib untuk kolom sensitif.
4. **Chart.js Lokal Terpin & Arsitektur Lintas Instrumen:**
   - Chart.js `4.4.7` disimpan lokal di `static/vendor/chartjs/chart.umd.min.js` (tanpa CDN eksternal), seluruh grafik bersifat 2D responsif dan selalu didampingi tabel data paralel.
   - `report_builder.py` menarik daftar pertanyaan secara dinamis dari konfigurasi `Instrument`/`AlgorithmVersion` (diuji langsung dengan instrumen `PHQ_4`), tidak meng-hardcode MMYS.

---

## 2. Daftar Halaman Analitik & Bukti Screenshot

- `/analitik/dashboard/` — Dashboard Analitik Utama Puskesmas (`docs/screenshots_s5/01_master_dashboard.png`)
- `/analitik/cakupan/` — Analitik Cakupan & Perbandingan Periode (`docs/screenshots_s5/02_cakupan_skrining.png`)
- `/analitik/risiko-kasus/` — Analitik Risiko `Q7–Q11` & Manajemen Kasus/Rujukan
- `/analitik/kualitas-data/` — Dashboard Kualitas Data (NIK opsional)
- `/analitik/laporan/builder/` — Custom Report Builder & Template Tersimpan
- `/analitik/laporan/` — Pusat Laporan & Riwayat `ReportRun` (`docs/screenshots_s5/03_report_center.png`)
- `/guru/dashboard/` — Dashboard Sekolah dengan proteksi `n < 5` + Chart.js lokal (`docs/screenshots_s5/04_guru_dashboard_suppressed.png`)
