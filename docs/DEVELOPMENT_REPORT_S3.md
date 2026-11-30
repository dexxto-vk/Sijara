# Laporan Pengembangan SIJARA — Tahap S3 (P03: Clinical Scoring Engine MMYS)

- **Versi:** `0.4.0`
- **Tanggal:** `30/11/2026`
- **Basis Sebelumnya:** Tahap S2.1 (`v0.3.1`, 29/29 `pytest` lulus)
- **Lingkup:** Mesin Skoring Klinis **MMYS 10–18 tahun**, indikator risiko independen Q7–Q11, tata kelola versi algoritma 5 tahap, integrasi Dashboard Puskesmas & Portal Guru tersanitasi.

---

## 1. Ringkasan Implementasi

1. **Arsitektur Modul `apps/screening` (Deklaratif & Terversi):**
   - `Instrument`: Katalog instrumen skrining (`MMYS_10_18` aktif untuk simulasi; siap untuk perluasan PHQ-4, SRQ-20, EPDS pada tahap selanjutnya tanpa menulis ulang inti skoring).
   - `AlgorithmVersion`: Menyimpan definisi pertanyaan, opsi jawaban, aturan skoring JSON deklaratif (tanpa `eval`/`exec`), kategori interpretasi, referensi dokumen klinis, hasil validasi 21 *test vector*, serta riwayat persetujuan.
   - `ScreeningResult`: Menyimpan jawaban ternormalisasi, kategori ansietas independen (`Q1–Q3`), kategori depresi independen (`Q4–Q6`), status kelengkapan (`COMPLETE`/`INCOMPLETE`/`INVALID`/`PENDING_REVIEW`), penjelasan skoring, penanda `is_latest`, dan tautan ke `AlgorithmVersion`.
   - `RiskIndicator`: Menyimpan indikator risiko independen **`Q7`–`Q11`** (`SUBSTANCE_USE`, `SUICIDAL_IDEATION`, `SUICIDE_ATTEMPT`, `SELF_HARM`, `AUDITORY_HALLUCINATION`) secara terpisah dari skor ansietas/depresi.
   - `ScoringExecution`: Catatan audit eksekusi skoring beserta *checksum* SHA-256 dan deteksi eksekusi ganda (`SKIPPED_EXISTING`).

2. **Logika Skoring MMYS 10–18 Tahun (Terverifikasi terhadap `skrining mmys.xlsx`):**
   - **Ansietas (`Q1–Q3`) & Depresi (`Q4–Q6`) dievaluasi terpisah:**
     - `Tidak|Tidak|Tidak`, `Tidak|Ya|Tidak` → `NORMAL` (*Tidak menunjukkan kemungkinan gejala*)
     - `Tidak|Tidak|Ya`, `Ya|Tidak|Tidak`, `Tidak|Ya|Ya`, `Ya|Ya|Tidak` → `RINGAN` (*Kemungkinan gejala ringan*)
     - `Ya|Tidak|Ya`, `Ya|Ya|Ya` → `BERAT` (*Kemungkinan gejala berat*)
   - Jawaban kosong atau tidak dikenali **tidak pernah** diasumsikan `Tidak`/`NORMAL`; sistem menandai `INCOMPLETE` atau `INVALID` pada domain terdampak tanpa merusak domain lain yang lengkap.

3. **Tata Kelola Algoritma 5 Tahap, Immutability & Gerbang Produksi:**
   - Siklus hidup: `DRAFT` → `VALIDATED_SIMULATION` → `ACTIVE_SIMULATION` → `PENDING_CLINICAL_SIGN_OFF` → `ACTIVE_PRODUCTION` (plus `DEACTIVATED`).
   - Seluruh versi di luar `DRAFT` bersifat **immutable** (mutasi aturan/definisi ditolak pada level model `save()`).
   - Aktivasi produksi diblokir secara keras hingga 6 syarat terpenuhi: (1) 8 pola ansietas lulus, (2) 8 pola depresi lulus, (3) 5 kasus Q7–Q11 lulus, (4) konfirmasi tinjauan Buku Saku Skrining 2026, (5) sign-off klinis oleh akun **PJ Keswa**, dan (6) aktivasi akhir oleh **Administrator**.
   - Banner peringatan simulasi otomatis tampil di seluruh halaman selama mode simulasi aktif: *"Menunggu sign-off klinis PJ Keswa sebelum pemakaian data nyata."*

4. **Integrasi Auto-Scoring, Dashboard Anti Double-Counting & Isolasi Portal Guru:**
   - `record_screening_encounter` otomatis menjalankan `score_screening_record` untuk input manual maupun import CSV/Excel.
   - Dashboard Puskesmas menampilkan angka riil database dengan pemisahan tegas antara **peserta unik** dan **total catatan skrining** per sekolah.
   - Portal Guru (`visible_teacher_results_sanitized`) hanya menampilkan data siswa pada sekolah penugasan dengan status umum *"Perlu evaluasi / tindak lanjut Puskesmas."* — kode `Q7`–`Q11`, istilah risiko spesifik, jawaban mentah, dan NIK diblokir pada tingkat query, selector, template, dan RBAC (`HTTP 403` pada `/skrining/algoritma/` dan `/skrining/hasil/`).

---

## 2. Daftar Berkas Utama yang Ditambahkan / Diperbarui

- **Baru:** `apps/screening/{apps.py, mmys_reference.py, models.py, services.py, selectors.py, views.py, urls.py, migrations/0001_initial.py}`, `templates/screening/{algorithms.html, results.html}`, `tests/test_p03_s3_scoring.py`, `tests/fixtures/sample_mmys_q1_q11_sintetis.csv`.
- **Diperbarui:** `config/settings/base.py`, `config/urls.py`, `apps/core/context_processors.py`, `templates/base.html`, `apps/participants/services.py`, `apps/accounts/views.py`, `templates/portal_puskesmas/dashboard.html`, `templates/portal_guru/module.html`, `CHANGELOG.md`, `README.md`, `docs/*`.
