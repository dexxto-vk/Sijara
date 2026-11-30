# Changelog — SIJARA

Seluruh perubahan bermakna pada repositori SIJARA dicatat secara kronologis pada dokumen ini.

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
