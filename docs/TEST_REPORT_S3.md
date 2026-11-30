# Laporan Pengujian SIJARA — Tahap S3 (P03: Clinical Scoring Engine MMYS)

- **Versi:** `0.4.0`
- **Tanggal Uji:** `30/11/2026`
- **Lingkungan Uji Otomatis:** Linux 6.12, Python 3.11.2, Django 5.2.19, `pytest 9.2.0` (`config.settings.test`, SQLite in-memory).
- **Status Akhir:** **51/51 pengujian lulus (100%)** dalam `2.43s` — terdiri dari **29 tes regresi S1–S2.1** dan **22 tes baru S3**. `python3 manage.py check` melaporkan `0 issues`.

---

## 1. Matriks Cakupan Uji S3 (`tests/test_p03_s3_scoring.py`)

| Kelompok Uji | Jumlah Kasus | Hasil | Cakupan Verifikasi |
|---|---:|---|---|
| 8 Pola Ansietas MMYS (`Q1–Q3`) | 8 | Lulus | Seluruh kombinasi biner `Tidak|Tidak|Tidak` s.d. `Ya|Ya|Ya` → `NORMAL`, `RINGAN`, `BERAT` |
| 8 Pola Depresi MMYS (`Q4–Q6`) | 8 | Lulus | Seluruh kombinasi biner `Tidak|Tidak|Tidak` s.d. `Ya|Ya|Ya` → `NORMAL`, `RINGAN`, `BERAT` |
| Normalisasi, Incomplete & Invalid | 1 | Lulus | Sinonim `Ya`/`Tidak`/`1`/`0`, kosong → `INCOMPLETE`, tak dikenal → `INVALID`, domain tetap independen |
| Indikator Risiko Independen `Q7–Q11` | 1 | Lulus | Kelima item (`Q7` zat, `Q8` ide bunuh diri, `Q9` percobaan, `Q10` menyakiti diri, `Q11` halusinasi) tercatat terpisah tanpa mengubah skor ansietas/depresi |
| Lifecycle 5 Tahap, Gerbang Produksi & Immutability | 1 | Lulus | Validasi 21 vektor, blokir mutasi versi non-draft, blokir produksi sebelum tinjauan Buku Saku 2026 & sign-off PJ Keswa, RBAC sign-off khusus PJ Keswa |
| Auto-Scoring, Idempotency & Rekalkulasi Historis | 1 | Lulus | Skoring otomatis saat pencatatan, `SKIPPED_EXISTING` saat ulang, rekalkulasi khusus Admin menjaga riwayat `v1` dan menandai `v2` sebagai `is_latest=True` |
| Isolasi Portal Guru & Penyembunyian `Q7–Q11` | 1 | Lulus | HTTP 403 untuk `GURU` pada `/skrining/*` dan `NAKES` pada `/skrining/algoritma/`; HTML Portal Guru bebas `Q7–Q11`, istilah risiko spesifik, NIK, dan siswa sekolah lain; tampil status *"Perlu evaluasi / tindak lanjut Puskesmas."* dan banner simulasi |
| Dashboard Anti Double-Counting & Import CSV Sintetis | 1 | Lulus | 1 peserta diskrining 2 kali terhitung `unique_participants=1`, `total_screenings=2`; import `sample_mmys_q1_q11_sintetis.csv` otomatis menghasilkan `ScreeningResult` & `RiskIndicator` |
| Regresi S1, S2 & S2.1 | 29 | Lulus | Seluruh fitur otentikasi, RBAC, AES-256-GCM NIK, import/rollback, dan idempotency tetap utuh |

---

## 2. Catatan Kejujuran Lingkungan Uji

- Seluruh 51 tes otomatis di lingkungan sandbox berjalan menggunakan **SQLite in-memory** (`config.settings.test`) karena daemon PostgreSQL 16 tidak aktif di kontainer sandbox.
- Uji migrasi kondisional `pg_trgm` dan *trigram search* pada PostgreSQL 16 nyata tetap perlu dijalankan pada mesin lokal/Docker sebelum *deployment* produksi.
- Lulusnya 21 *test vector* otomatis **bukan** pengganti validasi klinis resmi; pemakaian untuk data pasien nyata tetap diblokir sistem hingga **PJ Keswa** melakukan sign-off klinis setelah meninjau Buku Saku Skrining 2026.
