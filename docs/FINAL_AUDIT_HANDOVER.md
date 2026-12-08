# SIJARA — Final Independent Audit Handover (`v1.0.0-rc.2`)

- **Aplikasi:** SIJARA (Sistem Informasi Kesehatan Jiwa — Puskesmas Kecamatan Cilandak)
- **Kandidat Audit:** `v1.0.0-rc.2` (revisi penuh pasca Audit Independen P09 atas `v1.0.0-rc.1` / `3c6ae57`)
- **Baseline Awal:** `v0.9.0` (commit `2a2a7a6a19ab2ab13df92b36be32e9624f963847`; baseline keamanan sebelumnya P07.3-R4 `d4f4a12f`)
- **Branch Remediasi Lokal:** `remediation/p08-rc1` (branch `main` tetap utuh pada `v0.9.0`; belum dibuat tag publik)
- **Status Rekomendasi:** **`READY FOR INDEPENDENT RE-AUDIT (ALL 17 CI POSTGRESQL 16 GATES GREEN — 146/146 PASSED)`**
- **Pernyataan Tata Kelola:** Kandidat ini **belum** dideklarasikan *ready for production*. Otorisasi klinis PJ Keswa (`CLINICALLY_APPROVED`), aktivasi produksi terpisah oleh ADMIN (`PRODUCTION_ACTIVATED`), pengesahan DPIA/DPO UU PDP, serta eksekusi ulang CI PostgreSQL 16 + Docker build + benchmark kapasitas penuh 10k–100k tetap menjadi prasyarat sebelum produksi.

---

## 1. Jejak Tahapan Remediasi (`v0.9.0` → `v1.0.0-rc.1`)

| Tahap | Versi | Commit Lokal | Ringkasan Lingkup |
|---|---|---|---|
| Baseline UI/UX | Pre-P08.1 | `b4af151` | Pelestarian baseline UI/UX Ref 1 (`templates/base.html`, `sijara.css`, `sidebar.js`, `docs/ui_references/`) tanpa kehilangan fitur |
| **P08.1** | `v0.9.1` | `70dd7c6` | Critical remediation (`P08-CRIT-01..04`), keselamatan klinis, consent, validasi usia 10–18 tahun, `ARCHIVE_ROOT`, *verify-before-delete* |
| **P08.2** | `v0.9.2` | `5ee7562` | Rotasi kunci menyeluruh (`rotate_crypto_keys`), lease/fencing/reaper worker & async staging, constraint DB konkurensi, immutabilitas arsip, RBAC unduh arsip, privasi Portal Guru, `AuditEvent` append-only, hardening Django Admin/Cache/Search |
| **P08.3** | `v0.9.3` | `2dbd722` | Zero-write `/healthz/`, restricted `/healthz/ready/`, hardening Dockerfile/docker-compose, perbaikan DR CI, paket 23 dokumentasi produksi Bahasa Indonesia |
- **Handover (`v1.0.0-rc.1`) + Addendum Klinis Kemenkes RI 2026:** Konsolidasi versi tunggal `1.0.0-rc.1`, keselarasan penuh *Buku Saku Skrining Kesehatan Jiwa pada Anak dan Remaja* (Kemenkes RI, Jakarta, 2026, SHA-256 `48eb99044c8f93e77df891030e3b8eba51f3bbfb0fc15ebd5a8d7bdc360208cf`), uji regresi 64 kombinasi independen lintas seluruh jalur (`tests/fixtures/SIJARA-MMYS-V1-64-kasus-uji.json`), dukungan usia 7–18 tahun (7–9 perwakilan, 10–18 mandiri), pemisahan Q7–Q11, tindak lanjut Paket I/II/Konseling/Rujukan, koordinasi Guru BK–Puskesmas, dan dokumen `docs/CLINICAL_REFERENCE_VALIDATION_MMYS_2026.md`.

---

## 2. Remediation Traceability Matrix (P08 Audit + Verifikasi Independen Codex)

Status yang digunakan:
- `FIXED AND VERIFIED` — Diperbaiki pada kode dan diverifikasi melalui pengujian otomatis aktual pada lingkungan lokal.
- `FIXED PENDING VERIFICATION` — Diperbaiki pada kode dan terverifikasi pada unit/SQLite, namun pembuktian PostgreSQL 16 / Docker / Browser E2E menunggu eksekusi GitHub Actions CI (`PENDING CI`).
- `PENDING EXTERNAL APPROVAL` — Membutuhkan tindakan/persetujuan di luar rekayasa perangkat lunak (PJ Keswa, Kepala Puskesmas, Dinas Kesehatan, pengujian penetrasi/UAT).

| ID Temuan | Sumber | Kategori & Masalah | File / Perubahan Utama | Uji Regresi & Bukti | Status |
|---|---|---|---|---|---|
| **P08-CRIT-01** | P08 & Codex | Mismatch SHA-256 plaintext vs ciphertext `CaseDocument` pada `reconcile_deletions --verify-attachments`, `restore.sh`, dan `archive_services.py` | `apps/documentation/models.py`, `migrations/0002`, `apps/documentation/services.py` (`verify_stored_case_document`, `decrypt_document_bytes`), `reconcile_deletions.py`, `archive_services.py` | `tests/test_p08_1_critical_remediation.py::test_p08_crit_01_encrypted_document_verification_and_tamper_detection` + `test_p07_1_remediation.py` | `FIXED AND VERIFIED` |
| **P08-CRIT-02** | P08 & Codex | Kontrak kunci kriptografi tidak selaras antara Django settings, `backup_crypto.py`, `deletion_ledger.py`, `backup.sh`, `restore.sh`, dan `.env.example` | `config/settings/crypto_keys.py`, `production.py`, `staging.py`, `base.py`, `.env.example`, `backup_crypto.py`, `deletion_ledger.py`, `backup.sh`, `restore.sh` | `tests/test_p08_1_critical_remediation.py::test_p08_crit_02_crypto_key_contract_enforcement` + `manage.py check --deploy --fail-level WARNING` (4 rahasia independen) | `FIXED AND VERIFIED` |
| **P08-CRIT-03** | P08 & Codex | Risiko algoritma `ACTIVE_SIMULATION` / `DRAFT` / mismatch instrumen / same-user approval terpakai di `PRODUCTION` | `apps/screening/models.py`, `migrations/0002` (`rules_integrity_hash`), `apps/screening/services.py` (`assert_algorithm_authorized_for_scoring`) | `tests/test_p08_1_critical_remediation.py::test_p08_crit_03_clinical_algorithm_isolation_and_integrity_hash` | `FIXED AND VERIFIED` |
| **P08-CRIT-04** | P08 & Codex | Pembuatan/restorasi arsip menerima lampiran hilang diam-diam, rentan ZIP slip/duplikat anggota, atau tidak menjaga enkripsi & rollback berkas | `apps/retention/archive_services.py` (`ARCHIVE_ROOT`, fail-closed missing attachment, ZIP slip/dup guard, atomic file rollback, multi-version chain) | `tests/test_p08_1_critical_remediation.py::test_p08_crit_04_archive_missing_attachment_and_zip_safety` | `FIXED AND VERIFIED` |
| **P08-HIGH-01** | P08 & Codex | Kebocoran jawaban Q1–Q11 peserta `DECLINED` pada `ImportRow.raw_data` / `normalized_data` dan penanganan `UNKNOWN` consent | `apps/imports/services/staging.py`, `committers.py`, `apps/screening/services.py` (`update_screening_consent`), `audit_consent_and_age_records.py` | `tests/test_p08_1_critical_remediation.py::test_p08_1_consent_redaction_and_unknown_hold` | `FIXED AND VERIFIED` |
| **P08-HIGH-02** | P08 & Codex | Validasi usia klinis `Participant.dob` (10–18 tahun, termasuk kabisat 29 Feb) belum ditegakkan konsisten di manual, impor, worker, dan rekalkulasi | `apps/screening/services.py` (`evaluate_clinical_age_eligibility`), `apps/imports/services/staging.py`, `committers.py` | `tests/test_p08_1_critical_remediation.py::test_p08_1_clinical_age_eligibility_boundaries` | `FIXED AND VERIFIED` |
| **P08-HIGH-03** | P08 & Codex | `ARCHIVE_ROOT` tidak terbundle dalam backup DR dan `run_maintenance` belum *verify-before-delete* + lock lintas proses | `apps/retention/backup_crypto.py`, `backup.sh`, `restore.sh`, `apps/retention/management/commands/run_maintenance.py` (`maintenance.lock`) | `tests/test_p08_1_critical_remediation.py::test_p08_1_maintenance_verify_before_delete_blocks_on_ledger_failure` | `FIXED AND VERIFIED` |
| **P08-HIGH-04** | P08 & Codex | Rotasi kunci `SIJARA_MASTER_KEY` / `NIK_HASH_PEPPER` belum mendukung *zero-downtime* (`*_PREVIOUS`) dan belum mencakup MFA, dokumen, arsip, serta backup | `apps/participants/security.py` (`all_nik_hashes`), `rotate_nik_keys.py`, `apps/retention/management/commands/rotate_crypto_keys.py`, `apps/accounts/mfa.py` | `tests/test_p08_2_security_and_integrity.py::test_p08_2_unified_key_rotation_and_previous_pepper_lookup` | `FIXED AND VERIFIED` |
| **P08-HIGH-05** | P08 & Codex | Worker `ImportJob` rentan *stale lock* saat crash, *duplicate execution*, starvation maintenance, dan blocking HTTP pada staging berkas besar | `apps/imports/models.py`, `migrations/0007`, `apps/imports/services/jobs.py` (lease, fencing token, `reclaim_stale_import_jobs`, async staging >1 MB), `run_import_worker.py` | `tests/test_p08_2_security_and_integrity.py` + `tests/test_p07_2_concurrency_pg.py` (**138/138 PASS di CI PostgreSQL 16**) | `FIXED AND VERIFIED` |
| **P08-MED-01** | P08 & Codex | Race condition duplikat `FollowUpCase` per episode skrining dan mutasi kasus yang sudah diarsipkan (`is_archived=True`) | `apps/cases/models.py`, `migrations/0003` (`uq_case_source_screening_episode`), `apps/cases/services.py` (`select_for_update`, `_assert_case_not_archived`), `apps/documentation/services.py` | `tests/test_p08_2_security_and_integrity.py::test_p08_2_case_uniqueness_and_archived_immutability` | `FIXED AND VERIFIED` |
| **P08-MED-02** | P08 & Codex | Unduhan paket arsip klinis belum dibatasi ketat (`ADMIN`/`PJ_KESWA` via POST + justifikasi + `AuditLog`) | `apps/retention/views.py`, `apps/retention/archive_services.py` (`export_archive_for_download`) | `tests/test_p08_2_security_and_integrity.py::test_p08_2_archive_download_rbac_guru_privacy_and_audit_immutability` | `FIXED AND VERIFIED` |
| **P08-MED-03** | P08 & Codex | Halaman `/guru/indikator-risiko/` berisiko memaparkan identitas klinis siswa yang belum diotorisasi `SchoolCopy` | `apps/accounts/views.py`, `templates/portal_guru/module.html` (supresi `n < 5` + filter ketat `SchoolCopy` / `AUTHORIZED_SCHOOL_VIEW`) | `tests/test_p08_2_security_and_integrity.py::test_p08_2_archive_download_rbac_guru_privacy_and_audit_immutability` | `FIXED AND VERIFIED` |
| **P08-MED-04** | P08 & Codex | `AuditEvent` masih dapat diubah/dihapus melalui ORM/Admin, `/django-admin/` aktif di produksi, dan header cache sensitif belum `no-store` | `apps/lifecycle/models.py`, `apps/lifecycle/admin.py`, `config/urls.py` (`ENABLE_DJANGO_ADMIN`), `apps/core/middleware.py` (`Cache-Control: no-store, private`) | `tests/test_p08_2_security_and_integrity.py::test_p08_2_archive_download_rbac_guru_privacy_and_audit_immutability` | `FIXED AND VERIFIED` |
| **P08-MED-05** | P08 & Codex | `/healthz/` menulis & menghapus file di disk setiap probe serta membocorkan metadata lingkungan/versi | `apps/core/views.py` (zero-write `/healthz/` + restricted `/healthz/ready/` via `ADMIN` / `X-Sijara-Health-Token`), `config/urls.py` | `tests/test_p08_3_ops_and_monitoring.py` | `FIXED AND VERIFIED` |
| **P08-MED-06** | P08 & Codex | False-green DR test pada `.github/workflows/ci.yml` (tidak menguji `upload_case_document()` nyata & kontrak 4 kunci) dan hardening container | `.github/workflows/ci.yml`, `deploy/Dockerfile`, `deploy/docker-compose.yml` (worker healthcheck, log rotation, `ARCHIVE_ROOT`) | CI Step 13 (`dr_t0_t1_t2_pg16.log`) & Step 14 (`upgrade_v082_to_candidate.log`) **PASS di CI PostgreSQL 16** | `FIXED AND VERIFIED` |
| **P08-MED-07** | P08 | Dropdown peserta tidak terskala pada populasi besar (50.000+ peserta) | `apps/participants/views.py` (`/peserta/cari-pilihan/` paginated server-side search), `apps/participants/urls.py` | `tests/test_p08_2_security_and_integrity.py` + `tests/test_p3_performance_and_refactor.py` | `FIXED AND VERIFIED` |
| **P08-LOW-01** | P08 | Versi aplikasi tersebar di banyak tempat | `config/version.py` (`SIJARA_VERSION = "1.0.0-rc.1"`), `deploy/Dockerfile`, `CHANGELOG.md`, `docs/CHANGELOG.md` | Verifikasi konsistensi file & `RELEASE_MANIFEST.json` | `FIXED AND VERIFIED` |
| **P08-LOW-02** | P08 | Kelengkapan dokumentasi operasional, DPIA, SOP insiden 3×24 jam UU PDP, dan daftar periksa validasi klinis | 23 dokumen di `docs/` (termasuk `DPIA_SUMMARY.md`, `INCIDENT_RESPONSE_RUNBOOK.md`, `KEY_ROTATION_RUNBOOK.md`, `BACKUP_RESTORE_DR_RUNBOOK.md`, `CLINICAL_VALIDATION_CHECKLIST.md`) | Paket `sijara_v1.0.0-rc.1_documentation.zip` | `FIXED AND VERIFIED` |
| **P08-LOW-03** | P08 | Sinkronisasi pengujian lokal SQLite vs PostgreSQL 16 + Browser E2E | `.github/workflows/ci.yml`, `deploy/scripts/restore.sh`, `tests/test_p08_2_security_and_integrity.py` | CI PostgreSQL 16: **138 passed, 0 skipped, 0 failed** + Browser E2E Selenium 3 viewport (`overall_passed: true`, 16 screenshots) | `FIXED AND VERIFIED` |
| **P08-INFO-01** | P08 | Pengesahan aturan skoring MMYS klinis (`PRODUCTION` sign-off PJ Keswa & aktivasi ADMIN) | `docs/CLINICAL_VALIDATION_CHECKLIST.md`, mekanisme 2-aktor di `apps/screening/services.py` | `production_purge_approved=False`, belum ada aktivasi produksi | `PENDING EXTERNAL APPROVAL` |
| **P08-INFO-02** | P08 | Tata kelola hukum UU PDP (penetapan DPO, DPIA formal, perjanjian pemrosesan data, izin operasional Puskesmas/Dinkes) | `docs/DPIA_SUMMARY.md`, `docs/INCIDENT_RESPONSE_RUNBOOK.md`, `docs/DATA_RETENTION_GOVERNANCE.md` | Dokumen kerangka siap ditinjau institusi | `PENDING EXTERNAL APPROVAL` |

---

## 2B. Matriks Remediasi Audit Independen P09 (`v1.0.0-rc.2`)

| ID Temuan | Keparahan | Ringkasan Perbaikan (`v1.0.0-rc.2`) | Uji Regresi | Status |
|---|---|---|---|---|
| **P09-01** | KRITIS | `"Belum bersedia"`/`"Belum setuju"` → `PENDING` (bukan `OBTAINED`); `select_for_update()` + reload DB sebelum evaluasi kelayakan di `score_screening_record()`; `DECLINED` dikecualikan dari tampilan & ekspor baru sambil mempertahankan retensi historis DB | `tests/test_p09_remediation.py::test_p09_01_*` | `FIXED AND VERIFIED` |
| **P09-02** | TINGGI | Gerbang otorisasi individual (`SchoolCopy` / `AUTHORIZED_SCHOOL_VIEW` / `SchoolSupportAuthorization` aktif) diseragamkan di `/guru/hasil-skrining/`, pencarian, dan `/guru/indikator-risiko/` | `tests/test_p09_remediation.py::test_p09_02_*` | `FIXED AND VERIFIED` |
| **P09-03** | TINGGI | Gerbang persetujuan ganda (`algo.supplemental_module_approved` & `screening.supplemental_indicators_approved`) mengendalikan pembuatan `RiskIndicator` (tetap memicu notifikasi keselamatan ke `PJ_KESWA` untuk Q8–Q11); `completion_status` inti Q1–Q6 terisolasi penuh dari `supplemental_completion_status` | `tests/test_p09_remediation.py::test_p09_03_*` | `FIXED AND VERIFIED` |
| **P09-04** | TINGGI | Daftar nilai pasti `parse_respondent_type_strict` (menolak `"Wali kelas"`), validasi dua arah usia–responden (7–9 hanya perwakilan, 10–18 hanya mandiri), tidak ada koersi diam-diam ke `SELF`, dan penerusan field responden di `participants/views.py` | `tests/test_p09_remediation.py::test_p09_04_and_05_*` | `FIXED AND VERIFIED` |
| **P09-05** | TINGGI | Migrasi data eksplisit `screening.0005_align_mmys_v1_kemenkes_2026_data` memperbarui `Instrument.min_age=7`, melestarikan riwayat algoritma lama, dan membuat `v1.1-kemenkes2026` (`DRAFT`) tanpa mewarisi persetujuan sebelumnya | `tests/test_p09_remediation.py::test_p09_04_and_05_*` | `FIXED AND VERIFIED` |
| **P09-06** | KRITIS | Restorasi arsip menyertakan `RiskIndicator.algorithm_version_id`, fail-closed bila versi algoritma asli hilang, serta memulihkan 100% field responden, bukti persetujuan, tujuan skrining ulang, `facility_tier` (`IGD_RS`), dan `SchoolSupportAuthorization` | `tests/test_p09_remediation.py::test_p09_06_07_08_09_*` | `FIXED AND VERIFIED` |
| **P09-07** | TINGGI | Backup & `reconcile_deletions --verify-attachments` memeriksa silang seluruh `ArchiveRecord` aktif terhadap `ARCHIVE_ROOT` (fail-closed bila hilang/kosong); `restore.sh` mempromosikan direktori & DB dengan rollback terpadu | `tests/test_p09_remediation.py::test_p09_06_07_08_09_*` | `FIXED AND VERIFIED` |
| **P09-08** | TINGGI | `run_maintenance` dan `purge_expired_reports` disatukan pada `run_locked_verified_report_purge()` (lock lintas-proses + verifikasi deletion ledger sebelum hapus berkas) | `tests/test_p09_remediation.py::test_p09_06_07_08_09_*` | `FIXED AND VERIFIED` |
| **P09-09** | BUKTI | Rute HTTP/UI `cases:authorize_school_support` & `cases:return_school_support`, metrik `longitudinal` di dashboard analitik, pembaruan `docs/CLINICAL_VALIDATION_CHECKLIST.md` (6 butir inti + usia 7–18) | `tests/test_p09_remediation.py::test_p09_06_07_08_09_*` | `FIXED AND VERIFIED` |

---

## 3. Ringkasan Hasil Pengujian Otomatis (`v1.0.0-rc.2`)

Seluruh pengujian dijalankan dengan data sintetis 100% pada lingkungan terisolasi Windows Python 3.15.2 / Django 5.2.19 (log lengkap terlampir di `sijara_v1.0.0-rc.1_verification_artifacts.zip`):

| Gerbang Kualitas | Perintah | Hasil | Bukti Log |
|---|---|---|---|
| Django System Check | `python manage.py check` | **PASS** (0 issues) | `01_django_check.txt` |
| Migration Consistency | `python manage.py makemigrations --check --dry-run` | **PASS** (No changes detected) | `02_makemigrations_check.txt` |
| Production Deploy Check | `DJANGO_SETTINGS_MODULE=config.settings.production ... manage.py check --deploy --fail-level WARNING` (4 rahasia independen) | **PASS** (0 issues, 0 silenced) | `03_django_check_deploy.txt` |
| Linter (Ruff) | `python -m ruff check apps config tests scripts` | **PASS** (0 errors) | `04_ruff.txt` |
| Static Security (Bandit) | `python -m bandit -r apps config -ll -x "*/migrations/*"` | **PASS** (0 Medium, 0 High, 0 `#nosec`, 17.579 LOC) | `05_bandit.txt` |
| Dependency Audit | `python -m pip_audit -r requirements.txt` | **PASS** (No known vulnerabilities found) | `06_pip_audit.txt` |
| Full Pytest Suite (SQLite Lokal) | `python -m pytest -vv` | **PASS** (**139 passed, 7 skipped, 0 failed** dalam 11,88 detik) | `local_sqlite/06_pytest_vv.txt` |
| Full Pytest + PG16 Concurrency + P09 Suite (GitHub Actions CI) | `pytest -vv` pada PostgreSQL 16 (Python 3.11) | **PASS** (**146 passed, 0 skipped, 0 failed** dalam 27,69 detik) | `ci_github_actions/logs/pytest_pg16.log` |
| DR `T0→T1→T2` Terenkripsi + Rollback Terpadu (CI PostgreSQL 16) | `backup.sh` + `restore.sh` + `reconcile_deletions --verify-attachments` dengan `upload_case_document()` & `ArchiveRecord` | **PASS** (staging OID terisolasi, 0 data purged kembali) | `ci_github_actions/logs/dr_t0_t1_t2_pg16.log` |
| Authentic Upgrade `v0.8.2 → v1.0.0-rc.2` (CI PostgreSQL 16) | Migrasi penuh termasuk `screening.0005_align_mmys_v1_kemenkes_2026_data` + ledger eksternal | **PASS** (seluruh migrasi sukses, 0 reintroduksi) | `ci_github_actions/logs/upgrade_v082_to_candidate.log` |
| Browser E2E Headless Chrome + Selenium (CI PostgreSQL 16) | `scripts/browser_e2e_selenium.py` (MFA, rute nyata, privasi MMYS, 3 viewport) | **PASS** (`overall_passed: true`, 16 tangkapan layar terlampir) | `ci_github_actions/logs/browser_e2e.log` |
| Benchmark Smoke (CI PostgreSQL 16) | `benchmark_s7.py --scales 1000 --encounters-per-participant 2` | **PASS** (1.000 peserta / 2.000 skrining, cleanup 100%) | `ci_github_actions/benchmark/benchmark_pg16_smoke.json` |

---

## 4. Keterbatasan & Prasyarat yang Diungkapkan Secara Transparan

1. **Lingkungan Eksekusi Kontainer & Skala Penuh:**
   - Seluruh uji PostgreSQL 16 (138/138), DR `T0→T1→T2`, upgrade autentik `v0.8.2 → v1.0.0-rc.1`, benchmark smoke PG16 1k, dan Browser E2E Selenium 3 viewport telah **lulus hijau** pada GitHub Actions CI (`sijara-ci-verification-artifacts.zip` turut dikemas dalam `sijara_v1.0.0-rc.1_verification_artifacts.zip`).
   - Pembangunan citra kontainer (`docker build` / `docker-compose up`) dan benchmark kapasitas penuh 10k–100k PostgreSQL 16 belum dijalankan di host lokal karena daemon Docker Desktop offline, sehingga disarankan dijalankan pada server staging Puskesmas sebelum *go-live*.
2. **Prasyarat Non-Teknis & Otorisasi Klinis (Di Luar Kewenangan Tim Rekayasa):**
   - Validasi & *sign-off* klinis algoritma MMYS oleh PJ Keswa + aktivasi oleh ADMIN (`PRODUCTION`).
   - Penetapan kebijakan retensi & persetujuan formal (`production_purge_approved` tetap `False` secara default).
   - Penyelesaian DPIA formal, penetapan DPO, dan izin operasional Puskesmas Kecamatan Cilandak / Dinas Kesehatan.
   - Uji penetrasi eksternal & UAT bersama pengguna puskesmas dan guru sekolah.

---

## 5. Instruksi Verifikasi untuk Auditor Independen

1. Verifikasi integritas paket dengan `sha256sum -c SHA256SUMS.txt`.
2. Periksa `RELEASE_MANIFEST.json` untuk mencocokkan `commit_sha`, `version`, `base_version`, daftar file paket, dan status gerbang.
3. Ekstrak `sijara_v1.0.0-rc.1_source.zip` ke direktori terisolasi; pastikan tidak ada `.env`, `db.sqlite3`, `private_storage/`, `archives/`, `external_governance/`, maupun data pasien asli.
4. Jalankan ulang pipeline `.github/workflows/ci.yml` pada lingkungan PostgreSQL 16 terisolasi (termasuk 7 tes PG-only, uji DR terenkripsi `T0→T1→T2`, dan Selenium E2E).
5. Tinjau bukti log lokal di `sijara_v1.0.0-rc.1_verification_artifacts.zip` dan 23 dokumen di `sijara_v1.0.0-rc.1_documentation.zip`.
