# Laporan Penyelesaian Pengembangan — SIJARA Stage S2.1 (Audit & Hardening)

**Tahap:** S2.1 — Source Code Audit, Verification & Hardening (`P02.1`)  
**Versi:** `0.3.1`  
**Tanggal:** 30 November 2026  
**Status Keseluruhan:** `READY FOR REVIEW` (seluruh celah audit P02.1 telah diperbaiki & 29/29 `pytest` lulus pada SQLite; pengujian PostgreSQL 16 langsung menunggu eksekusi di lingkungan Docker/PostgreSQL)

---

## A. Ringkasan Audit & Perbaikan yang Dilakukan
1. **Enkripsi NIK AES-256-GCM & Minimisasi Staging:** Mengganti enkripsi XOR+SHA256 dengan `AESGCM` (`cryptography`), memisahkan `NIK_ENCRYPTION_KEY`, `NIK_ENCRYPTION_KEY_PREVIOUS`, dan `NIK_HASH_PEPPER`, menyediakan `rotate_nik_keys`, serta menyensor/mengenkripsi NIK sebelum disimpan di `ImportRow`. Plaintext NIK hanya dapat didekripsi via `Participant.get_nik()` untuk keperluan export resmi oleh staf Puskesmas berwenang.
2. **Rollback Otomatis Berbasis `ImportBatchEffect`:** Setiap efek DB (`CREATE_SCHOOL`, `UPDATE_SCHOOL`, `CREATE_PARTICIPANT`, `UPDATE_PARTICIPANT`, `CREATE_ENROLLMENT`, `CREATE_SCREENING`, `CREATE_TARGET_SET`, `UPDATE_TARGET_SET`, `CREATE_TARGET_MEMBER`) kini dilacak otomatis beserta `before_snapshot`. Rollback memulihkan nilai lama secara atomik dan otomatis memblokir penghapusan jika peserta memiliki skrining atau target lain di luar batch.
3. **Dukungan Penuh Dataset `SCHOOLS` & Perbaikan `INDIVIDUAL_TARGETS`:** Import `SCHOOLS` memetakan NPSN, jenjang, alias, serta mendukung rollback; `INDIVIDUAL_TARGETS` kini menautkan peserta yang sudah ada ke `TargetMember` tanpa membuat duplikat.
4. **Idempotensi Import, Respons `q1`–`q11`, & Consent Eksplisit:** Berkas identik diblokir secara default kecuali memakai override eksplisit beraudit; seluruh pertanyaan `q1`–`q11` dan kolom pertanyaan tambahan disimpan apa adanya; `ScreeningRecord.consent_status` memakai `UNKNOWN`/`PENDING`/`OBTAINED`/`DECLINED` tanpa asumsi otomatis `True`.
5. **State Machine, Proteksi ZIP Bomb, `IdSequence` & `pg_trgm`:** Transisi batch ditegakkan di service layer; `.xlsx` dicek ukuran ekstrak maks 50 MB, maks 20 sheet, maks 50.000 baris, maks 150 kolom; ID SIJARA/Screening/Batch memakai `IdSequence` dengan `select_for_update()`; migrasi kondisional `pg_trgm` + `TrigramSimilarity` siap untuk PostgreSQL 16.
