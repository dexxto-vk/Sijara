# Laporan Pengujian Otomatis — SIJARA Stage S1

**Tanggal Eksekusi:** 30 November 2026  
**Status Ringkas:** **16 LULUS / 0 GAGAL / 0 DILEWATI** (`pytest -vv`) · `manage.py check` **0 isu**

---

## A. Lingkungan Pengujian
- **Sistem Operasi:** Linux (`6.12.105+ x86_64`)
- **Python:** `3.11.2`
- **Django:** `5.2.19`
- **Database Uji:** SQLite in-memory (`config.settings.test`)
- **Dependensi Relevan:** `pytest 9.2.0`, `pytest-django 4.14.0`, `openpyxl 3.1.5`, `Pillow 11.1.0`, `argon2-cffi`, `dj-database-url`

## B. Matriks Eksekusi Pengujian

| Test Case | Kategori | Hasil yang Diharapkan | Hasil Aktual | Status |
| --- | --- | --- | --- | --- |
| `test_p01_registration_nakes_pj_guru_and_block_admin` | Integrasi / Auth | Nakes & Guru sukses daftar → `/menunggu-persetujuan/`; Admin ditolak | Sesuai ekspektasi | TESTED SUCCESSFULLY |
| `test_p01_login_throttling_and_password_reset_non_enumeration` | Keamanan | Percobaan gagal ke-6 → HTTP 429; reset sandi email tak ada tetap redirect generik | Sesuai ekspektasi | TESTED SUCCESSFULLY |
| `test_p01_deactivate_self_approval_prevention_and_logout_invalidation` | Keamanan / Sesi | Anti-*self-approval*/*self-deactivate*, logout hapus sesi, akun nonaktif ditolak login | Sesuai ekspektasi | TESTED SUCCESSFULLY |
| `test_p01_seed_s1_demo_meets_section10_counts` | Database / Seed | 1 Admin, >=2 Nakes, 1 PJ, >=3 Guru, >=5 sekolah, >=30 peserta, ada tanpa NIK & alamat kosong | Sesuai ekspektasi | TESTED SUCCESSFULLY |
| `test_public_registration_creates_pending_user_and_audit` | Unit / Audit | User baru berstatus `PENDING` + `AuditEvent` tercatat | Sesuai ekspektasi | TESTED SUCCESSFULLY |
| `test_public_registration_blocks_admin_role` | Keamanan | `register_public_user(role=ADMIN)` memicu `ValidationError` | Sesuai ekspektasi | TESTED SUCCESSFULLY |
| `test_pending_and_rejected_users_cannot_login` | Auth | Akun pending redirect `/menunggu-persetujuan/`, ditolak tetap gagal login | Sesuai ekspektasi | TESTED SUCCESSFULLY |
| `test_only_admin_can_approve_and_nakes_cannot_escalate` | RBAC | Nakes mendapat `PermissionDenied` & HTTP 403; hanya Admin bisa approve | Sesuai ekspektasi | TESTED SUCCESSFULLY |
| `test_guru_rbac_strict_readonly_and_school_isolation` | RBAC / Isolasi | Multi-guru 1 sekolah, 4 rute GET 200 / POST 405, rute Puskesmas/Admin 403, isolasi sekolah | Sesuai ekspektasi | TESTED SUCCESSFULLY |
| `test_school_alias_normalization_and_bnba_age_fallback` | Unit | Normalisasi alias ejaan & fallback rentang usia `7-14` / `15-18` | Sesuai ekspektasi | TESTED SUCCESSFULLY |
| `test_clean_database_starts_empty_and_superuser_can_login` | Database | DB baru kosong (0 user, 0 sekolah); superuser dapat login | Sesuai ekspektasi | TESTED SUCCESSFULLY |
| `test_nik_encryption_and_normalizer` | Keamanan / Unit | NIK terenkripsi + `nik_hash` (bukan plaintext), `-` → `None` | Sesuai ekspektasi | TESTED SUCCESSFULLY |
| `test_age_zero_fallback_uses_school_level` | Unit | Usia 0 / DOB kosong memetakan otomatis ke `7-14` / `15-18` | Sesuai ekspektasi | TESTED SUCCESSFULLY |
| `test_headerless_xlsx_import_needs_review_commit_and_safe_rollback` | Integrasi S2 | Import `.xlsx` tanpa header, `NEEDS_REVIEW`, commit, blokir rollback saat ada dependensi, rollback aman | Sesuai ekspektasi | TESTED SUCCESSFULLY |
| `test_guru_blocked_from_s2_routes` | RBAC | Guru mendapat HTTP 403 pada `/peserta/`, `/peserta/sasaran/`, `/import/` | Sesuai ekspektasi | TESTED SUCCESSFULLY |
| `test_grade_normalizer_extracts_numeric_without_subclass` | Unit | `VIII-A` → `8`, `11.0` → `11`, `Kelas 10 IPA 1` → `10` | Sesuai ekspektasi | TESTED SUCCESSFULLY |
| Uji PostgreSQL 16 + `pg_trgm` langsung | Database | Migrasi & indeks berjalan di PostgreSQL 16 | Tidak dijalankan (tidak ada layanan PostgreSQL aktif di VM) | TEST BLOCKED BY ENVIRONMENT |
| Uji visual responsif HP/Desktop (Playwright/Browser E2E) | UI | Tata letak bersih di 375px, 768px, 1280px | Belum diimplementasikan | NOT IMPLEMENTED |

## C. Bukti Eksekusi Verbatim

```text
$ python3 manage.py check
System check identified no issues (0 silenced).

$ python3 -m pytest -vv
collected 16 items
tests/test_p01_s1_acceptance.py::test_p01_registration_nakes_pj_guru_and_block_admin PASSED [  6%]
tests/test_p01_s1_acceptance.py::test_p01_login_throttling_and_password_reset_non_enumeration PASSED [ 12%]
tests/test_p01_s1_acceptance.py::test_p01_deactivate_self_approval_prevention_and_logout_invalidation PASSED [ 18%]
tests/test_p01_s1_acceptance.py::test_p01_seed_s1_demo_meets_section10_counts PASSED [ 25%]
tests/test_s1_foundation.py::test_public_registration_creates_pending_user_and_audit PASSED [ 31%]
tests/test_s1_foundation.py::test_public_registration_blocks_admin_role PASSED [ 37%]
tests/test_s1_foundation.py::test_pending_and_rejected_users_cannot_login PASSED [ 43%]
tests/test_s1_foundation.py::test_only_admin_can_approve_and_nakes_cannot_escalate PASSED [ 50%]
tests/test_s1_foundation.py::test_guru_rbac_strict_readonly_and_school_isolation PASSED [ 56%]
tests/test_s1_foundation.py::test_school_alias_normalization_and_bnba_age_fallback PASSED [ 62%]
tests/test_s1_foundation.py::test_clean_database_starts_empty_and_superuser_can_login PASSED [ 68%]
tests/test_s2_data_processing.py::test_nik_encryption_and_normalizer PASSED [ 75%]
tests/test_s2_data_processing.py::test_age_zero_fallback_uses_school_level PASSED [ 81%]
tests/test_s2_data_processing.py::test_headerless_xlsx_import_needs_review_commit_and_safe_rollback PASSED [ 87%]
tests/test_s2_data_processing.py::test_guru_blocked_from_s2_routes PASSED [ 93%]
tests/test_s2_data_processing.py::test_grade_normalizer_extracts_numeric_without_subclass PASSED [100%]
============================== 16 passed in 0.86s ==============================
```

## D. Laporan Bug Terbuka
Tidak ada bug kritis/fungsional terbuka pada 16 skenario yang diuji. Keterbatasan lingkungan dan utang teknis terdokumentasi secara transparan pada `docs/KNOWN_ISSUES.md`.
