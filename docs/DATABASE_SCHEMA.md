# Skema Database Aktual SIJARA (`DATABASE_SCHEMA.md`)

**Status:** Dokumentasi ini hanya memuat tabel, kolom, relasi, dan migrasi yang **benar-benar ada** pada kode sumber versi `0.2.0`.

## 1. Daftar Model & Tabel Aktif

### `apps.accounts`
- **`User`** (`accounts_user`, PK: `id` UUID)
  - Kolom: `email` (UQ, idx), `full_name`, `phone`, `role` (`ADMIN`, `PJ_KESWA`, `NAKES`, `GURU`, idx), `approval_status` (`PENDING`, `APPROVED`, `REJECTED`, `INACTIVE`, idx), `institution`, `requested_unit`, `assigned_school` (FK → `School`, nullable, `SET_NULL`), `is_active`, `is_staff`, `verified_by` (FK → `User`, nullable, `SET_NULL`), `verified_at`, `created_at`, `updated_at`.
  - Migrasi: `0001_initial.py`, `0002_user_assigned_school_user_institution_user_phone_and_more.py`.

### `apps.schools`
- **`School`** (`schools_school`, PK: `id` UUID)
  - Kolom: `npsn` (nullable UQ), `name` (UQ), `level` (`SD`, `SMP`, `SMA`, `SMK`, `MA`), `address`, `kelurahan`, `kecamatan`, `pic_name`, `contact_info`, `active` (idx), `created_at`, `updated_at`.
- **`SchoolAlias`** (`schools_schoolalias`, PK: `id` UUID)
  - Kolom: `school` (FK → `School`, `CASCADE`), `alias_name`, `normalized_alias` (UQ, idx), `created_at`.
- **`SchoolMembership`** (`schools_schoolmembership`, PK: `id` UUID)
  - Kolom: `user` (FK → `User`, `PROTECT`), `school` (FK → `School`, `PROTECT`), `active_from`, `active_to` (nullable), `assigned_by` (FK → `User`, nullable), `created_at`.
  - Constraint: `uq_school_membership_user_school_start` (`user`, `school`, `active_from`).
  - Migrasi: `0001_initial.py`, `0002_school_contact_info_school_kecamatan.py`.

### `apps.participants` (Fondasi S1/S2)
- **`Participant`** (`participants_participant`, PK: `id` UUID)
  - Kolom: `sijara_id` (UQ, idx, format `SIJARA-00001`), `full_name`, `normalized_name` (idx), `nik_status` (`ADA`/`TIDAK_ADA`), `nik_encrypted` (teks terenkripsi), `nik_hash` (HMAC-SHA256 nullable UQ, idx), `nisn` (nullable, idx), `dob` (nullable), `age_years` (nullable), `sex` (`L`/`P` nullable), `address_text`, `kelurahan`, `kecamatan`, `phone`, `source_batch_code` (idx), `created_at`, `updated_at`.
- **`Enrollment`** (`participants_enrollment`, PK: `id` UUID)
  - Kolom: `participant` (FK → `Participant`, `CASCADE`), `school` (FK → `School`, `PROTECT`), `grade` (integer `1..12` tanpa sub-kelas, idx), `school_year`, `valid_from`, `valid_to`, `is_current` (idx), `created_at`.
- **`ReportingPeriod`** (`participants_reportingperiod`, PK: `id` UUID): `code` (UQ), `year` (idx), `month`, `label`, `start_date`, `end_date`, `is_active` (idx).
- **`TargetSet`** (`participants_targetset`, PK: `id` UUID): `school` (FK, `PROTECT`), `period` (FK, `PROTECT`), `instrument_code`, `mode` (`AGGREGATE`/`INDIVIDUAL`), `target_count`. Constraint: `uq_target_set_school_period_instrument`.
- **`TargetMember`** (`participants_targetmember`, PK: `id` UUID): `target_set` (FK, `CASCADE`), `participant` (FK, `PROTECT`), `eligibility_status`. Constraint: `uq_target_member_set_participant`.
  - Migrasi: `0001_initial.py`, `0002_participant_age_years.py`.

### `apps.imports` (Fondasi S2)
- **`ImportMappingTemplate`**, **`ImportBatch`**, **`ImportRow`** (`imports_importbatch`, `imports_importrow`, `imports_importmappingtemplate`).
  - Migrasi: `0001_initial.py`, `0002_initial.py`.

### `apps.lifecycle` / `apps.audit`
- **`AuditEvent`** (diekspor sebagai `AuditLog` di `apps.audit.services`, PK: `id` UUID)
  - Kolom: `actor` (FK → `User`, nullable, `SET_NULL`), `action` (idx), `object_type`, `object_id`, `summary`, `metadata` (JSON), `created_at` (idx).
  - Migrasi: `0001_initial.py`.
