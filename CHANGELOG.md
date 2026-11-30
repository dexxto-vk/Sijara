# Changelog — SIJARA

Seluruh perubahan bermakna pada repositori SIJARA dicatat secara kronologis pada dokumen ini.

---

## [0.4.0] — Tahap S3 (Clinical Scoring Engine MMYS 10–18 Tahun — P03) — 2026-11-30

### Added
- Modul baru **`apps/screening`** untuk mesin skoring klinis deklaratif, terversi, dan dapat diaudit:
  - Model `Instrument`, `AlgorithmVersion`, `ScreeningResult`, `RiskIndicator`, dan `ScoringExecution` (`screening/migrations/0001_initial.py`).
  - Referensi konfigurasi deklaratif `apps/screening/mmys_reference.py` untuk **MMYS 10–18 tahun v1.0** (Q1–Q11, 8 pola ansietas Q1–Q3, 8 pola depresi Q4–Q6, indikator risiko independen Q7–Q11, serta 21 *validation test vector* terpadu).
  - **Lifecycle 5 tahap + Immutability** pada `AlgorithmVersion`: `DRAFT` → `VALIDATED_SIMULATION` → `ACTIVE_SIMULATION` → `PENDING_CLINICAL_SIGN_OFF` → `ACTIVE_PRODUCTION` (plus `DEACTIVATED`). Versi yang telah divalidasi/dipublikasikan bersifat *immutable* (perubahan aturan ditolak oleh `save()`).
  - **Pemisahan ketat Simulasi vs Produksi:** Aktivasi produksi diblokir hingga seluruh 6 gerbang terpenuhi (8 pola ansietas lulus, 8 pola depresi lulus, 5 kasus Q7–Q11 lulus, tinjauan Buku Saku Skrining 2026 tercatat, sign-off klinis **PJ Keswa** tercatat, dan aktivasi akhir oleh **Administrator**).
  - Banner peringatan simulasi otomatis pada seluruh antarmuka selama mode simulasi aktif: *"Menunggu sign-off klinis PJ Keswa sebelum pemakaian data nyata."*
  - Integrasi *auto-scoring* deterministik pada `record_screening_encounter` (baik input manual maupun import CSV/Excel) dengan pencegahan eksekusi ganda (`SKIPPED_EXISTING`) serta rekalkulasi historis terkontrol khusus Administrator (`recalculate_all_for_algorithm`) tanpa menimpa riwayat versi sebelumnya.
  - Halaman **`/skrining/algoritma/`** (khusus `ADMIN` & `PJ_KESWA`, HTTP 403 untuk `NAKES` & `GURU`) dan **`/skrining/hasil/`** (khusus staf Puskesmas `ADMIN`/`PJ_KESWA`/`NAKES`, HTTP 403 untuk `GURU`).
  - Integrasi metrik skoring riil dan **anti double-counting** (memisahkan *peserta unik* vs *total catatan skrining*) pada Dashboard Puskesmas dan Portal Guru.
  - Proyeksi ketat tersanitasi pada Portal Guru (`visible_teacher_results_sanitized`): menyembunyikan total kode/detail indikator risiko Q7–Q11 (penggunaan zat, ide/percobaan bunuh diri, menyakiti diri, halusinasi auditorik), jawaban mentah, NIK, dan catatan klinis; Guru hanya melihat status umum *"Perlu evaluasi / tindak lanjut Puskesmas."* khusus sekolah penugasan.
  - Dataset uji sintetis `tests/fixtures/sample_mmys_q1_q11_sintetis.csv` dan suite uji lengkap `tests/test_p03_s3_scoring.py` (22 kasus uji baru; total **51/51 `pytest` lulus**).

### Database
- Migrasi baru: `screening.0001_initial`.

---

## [0.3.1] — Tahap S2.1 (Audit Keamanan, Verifikasi & Hardening P02.1) — 2026-11-30

### Security
- Mengganti enkripsi NIK kustom (XOR+SHA256) dengan **AES-256-GCM terotentikasi (`cryptography.hazmat.primitives.ciphers.aead.AESGCM`)** menggunakan variabel lingkungan terpisah `NIK_ENCRYPTION_KEY`, `NIK_ENCRYPTION_KEY_ID`, `NIK_ENCRYPTION_KEY_PREVIOUS`, dan `NIK_HASH_PEPPER`.
- Menambahkan dukungan rotasi kunci berversi (`v2:<key_id>:...`) serta command `python manage.py rotate_nik_keys` untuk memigrasi token lama tanpa kehilangan data.
- Menghapus seluruh NIK *plaintext* dari `ImportRow.raw_data` (diganti `mask_nik`, mis. `3174••••••••0001`), `ImportRow.normalized_data` (disimpan sebagai `nik_encrypted` + `nik_hash` + `nik_masked`), dan log audit; dekripsi *plaintext* hanya dilakukan melalui `Participant.get_nik()` saat export resmi oleh staf berwenang.
- Menambahkan proteksi ZIP bomb pada `.xlsx` (batas ukuran *uncompressed* 50 MB, maks 20 worksheet, maks 50.000 baris, maks 150 kolom) serta deteksi encoding & delimiter CSV.

### Added
- Model `ImportBatchEffect` untuk pelacakan efek database otomatis per baris (`CREATE_SCHOOL`, `UPDATE_SCHOOL`, `CREATE_PARTICIPANT`, `UPDATE_PARTICIPANT`, `CREATE_ENROLLMENT`, `CREATE_SCREENING`, `CREATE_TARGET_SET`, `UPDATE_TARGET_SET`, `CREATE_TARGET_MEMBER`) lengkap dengan `before_snapshot`.
- Model `IdSequence` (`apps/core/models.py`) dengan `select_for_update()` untuk generasi `sijara_id`, `screening_code`, dan `batch_code` yang aman terhadap konkurensi.
- Implementasi penuh commit & rollback untuk dataset **`SCHOOLS`** (NPSN, jenjang, alias, pembaruan terkontrol).
- Migrasi kondisional PostgreSQL `pg_trgm` (`participants/0005_pg_trgm_index.py`) dan pencarian `TrigramSimilarity` dengan fallback `icontains` untuk SQLite.
- Suite uji hardening `tests/test_p02_1_hardening.py` (8 skenario uji baru; total **29/29 `pytest` lulus**).

### Changed
- Memperbaiki import `INDIVIDUAL_TARGETS` agar peserta yang sudah ada tetap cocok tanpa diduplikasi dan ditambahkan sebagai `TargetMember`.
- Mengubah `ScreeningRecord.consent_given` menjadi `consent_status` eksplisit (`UNKNOWN`, `PENDING`, `OBTAINED`, `DECLINED`), `consent_source`, `consent_timestamp`, dan `consent_recorded_by` — data import tanpa bukti persetujuan tidak pernah diasumsikan `OBTAINED`.
- Memperketat *idempotency* import berdasarkan `(file_hash, dataset_type, period, sheet_name, instrument_code)` dengan blokir default dan opsi *override* eksplisit beraudit.
- Memperluas penyimpanan respons mentah skrining agar menyimpan **seluruh pertanyaan `q1`–`q11` dan kolom pertanyaan tambahan** tanpa menghitung skor klinis.
- Menegakkan *state machine* `ImportBatch` di service layer.

### Database
- Migrasi `core.0001_initial`, `imports.0005_...`, `participants.0004_...`, dan `participants.0005_pg_trgm_index`.

---

## [0.3.0] — Tahap S2 (Penyelarasan P02: Database & Data Processing Engine) — 2026-11-30
- Menambahkan `ScreeningRecord`, `ParticipantChangeLog`, `ReportingPeriod` multi-tipe, deteksi *multi-sheet*, *column mapping* + *fuzzy confidence*, dan format tanggal `dd/mm/yyyy`.

## [0.2.0] — Tahap S1 (Penyelarasan P01: Foundation & Authentication) — 2026-11-30
- Batas 14 modul Django, 7 halaman otentikasi, login throttling, Approval Center Admin, dan `seed_s1_demo` (opt-in `DEBUG=True`).

## [0.1.0] — Fondasi Awal S1 & Modul Awal S2 — 2026-11-30
- Struktur awal Django 5.2 LTS, Custom UUID User, School/Alias/Membership, RBAC, dan 3 logo resmi.
