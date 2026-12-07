# Laporan Pengujian Otomatis — SIJARA Stage S2.1

**Tanggal Eksekusi:** 30 November 2026  
**Status Ringkas:** **29 LULUS / 0 GAGAL / 0 DILEWATI** (`pytest -vv`) · `manage.py check` **0 isu**

---

## A. Bukti Eksekusi Verbatim (`29 passed in 1.91s`)

Seluruh suite uji S1 (`4` + `7`), S2 (`5` + `5`), dan S2.1 Hardening (`8`) dieksekusi langsung setelah perbaikan terakhir dan seluruhnya **LULUS**:
- `test_p02_1_nik_aes256gcm_tamper_wrong_key_and_rotation`: **PASSED** (verifikasi enkripsi `v2:k1`, penolakan ciphertext dimodifikasi, penolakan kunci salah, dan rotasi kunci ke `k2` via `rotate_nik_keys`).
- `test_p02_1_no_plaintext_nik_in_import_staging_or_audit`: **PASSED** (nol NIK plaintext di `ImportRow.raw_data`, `normalized_data`, dan `AuditLog`; dekripsi export via `get_nik()` utuh).
- `test_p02_1_school_import_individual_targets_and_rollback`: **PASSED**.
- `test_p02_1_aggregate_target_update_and_enrichment_rollback`: **PASSED**.
- `test_p02_1_idempotency_q1_q11_and_consent_unknown`: **PASSED**.
- `test_p02_1_rollback_blocks_participant_with_subsequent_screening`: **PASSED**.
- `test_p02_1_state_machine_and_file_validation_limits`: **PASSED** (proteksi ZIP bomb >50 MB, sheet/header invalid, state machine).
- `test_p02_1_unique_sijara_id_sequence_generation`: **PASSED**.

## B. Status Lingkungan
- **Diujikan di VM:** SQLite in-memory (`config.settings.test`) — 29/29 lulus.
- **Belum diujikan di VM (`TEST BLOCKED BY ENVIRONMENT`):** Migrasi `0005_pg_trgm_index` dan `TrigramSimilarity` di **PostgreSQL 16** (perlu dijalankan melalui `docker compose -f deploy/docker-compose.yml up` di mesin lokal/staging).
