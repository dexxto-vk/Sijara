# SIJARA — Final Independent Audit Handover (`v1.0.0-rc.3`)

- **Aplikasi:** SIJARA (Sistem Informasi Kesehatan Jiwa — Puskesmas Kecamatan Cilandak)
- **Kandidat Audit:** `v1.0.0-rc.3` (remediasi penuh pasca Audit Independen P09.2 atas `v1.0.0-rc.2` / `285fede8dc12aa2b7d6c9138362bb54c3430b2ee`, penguatan P09.3 `5897b0b`, penutupan temuan Carbon `39b6ae5`, Codex `c053d6d` & `f65faa0`, serta Claude Opus F1/F2/F9 `c5b178a`)
- **Baseline Awal (`v0.9.0`):** commit `2a2a7a6a19ab2ab13df92b36be32e9624f963847` (terjaga utuh dalam riwayat Git)
- **Baseline RC.2 Sebelumnya:** `v1.0.0-rc.2` (commit `285fede8dc12aa2b7d6c9138362bb54c3430b2ee`; `sijara_v1.0.0-rc.2_source.zip` SHA-256 `78e7ad95d8530715b22d8f24c7bfe0104e901c27feffae3a7c04cd4df2f534fb`)
- **Branch & Commit Kode Terverifikasi CI:** `main` / `c5b178ae86cbd2f14d0d5425acef27069a98e3de` (sudah di-merge bersih ke `main` melalui PR `#2` & PR `#3`; identik 100% dengan `ci_provenance.log` Run `48704650016`; `HEAD` rilis pada `source.zip` hanya menambahkan sinkronisasi dokumen `docs/FINAL_AUDIT_HANDOVER.md` agar identik *byte-for-byte* di seluruh paket; belum dibuat tag produksi `v1.0.0`)
- **Status Rekomendasi:** **`SIAP AUDIT EKSTERNAL & STAGING (CI POSTGRESQL 16 & CHROME E2E ON MAIN LULUS HIJAU — 175/175 PASSED)`**
- **Pernyataan Tata Kelola:** Kandidat ini **belum** dideklarasikan *siap produksi*. Seluruh gerbang teknis lokal dan GitHub Actions CI PostgreSQL 16 + Chrome E2E pada `main` (Run `48704650016`: **175 passed, 0 skipped, 0 failed**; DR `T0→T1→T2` + `ArchiveRecord`; upgrade `v0.8.2 → v1.0.0-rc.3`; Browser E2E 24 checks / 18 screenshots; `ruff`/`bandit`/`pip-audit`/`check --deploy`; benchmark smoke PG16 1k) telah lulus hijau atas commit kode `c5b178ae86cbd2f14d0d5425acef27069a98e3de`. Namun `docker build` / `docker-compose up`, benchmark kapasitas penuh 10k–100k PostgreSQL 16, otorisasi klinis PJ Keswa (`CLINICALLY_APPROVED`), aktivasi produksi terpisah oleh ADMIN (`PRODUCTION_ACTIVATED`), penetapan kebijakan DPO/UU PDP, dan persetujuan `production_purge_approved` tetap menjadi prasyarat sebelum produksi.

---

## 1. Jejak Tahapan & Baseline Versi

| Tahap | Versi | Branch / Commit | Catatan |
|---|---|---|---|
| Baseline | `v0.9.0` | `main` (`2a2a7a6`) | Utuh, tidak tersentuh |
| Remediasi P08.1–P08.3 + Addendum 2026 | `v1.0.0-rc.1` | `remediation/p08-rc1` (`3c6ae57`) | Diaudit pada P09 |
| Remediasi P09 | `v1.0.0-rc.2` | `remediation/p08-rc1` (`285fede`) | Diaudit pada P09.2 (5 GAGAL, 3 PARSIAL, 1 LULUS) |
| **Remediasi P09.2–P09.3 + Audit Carbon, Codex, & Claude Opus (Kandidat Ini)** | **`v1.0.0-rc.3`** | **`main` (`c5b178a`, PR `#2` & `#3`)** | **Menutup seluruh 5 GAGAL + 3 PARSIAL + temuan Carbon, Codex, & Opus F1/F2/F9; CI PG16 on `main` 175/175 hijau** |

---

## 2. Matriks Ketertelusuran Remediasi (`285fede` → `c5b178a`)

| ID Temuan | Vonis P09.2 (RC.2) | Ringkasan Perbaikan pada RC.3 (`c5b178a`) | Berkas Utama | Status RC.3 |
|---|---|---|---|---|
| **P09-01** | **GAGAL** | Allowlist eksak `_CONSENT_OBTAINED_EXACT`; negasi informal → `DECLINED`; frasa ambigu & kosong → `UNKNOWN`; rekonstruksi arsip kosong default `UNKNOWN`; **eksklusi penuh `DECLINED` dari cakupan skrining, metrik longitudinal, statistik dashboard, dan ekspor `SCREENING_RECORDS`**; **pencabutan persetujuan menonaktifkan `ScreeningResult` & menghapus `RiskIndicator` aktif**, dan **persetujuan ulang (`PENDING`/`UNKNOWN → OBTAINED`) memulihkan hasil aktif & indikator risiko (`allow_recalculate=True`)**. | `apps/imports/services/staging.py`, `apps/retention/archive_services.py`, `apps/analytics/aggregations.py`, `apps/analytics/services.py`, `apps/analytics/report_builder.py`, `apps/screening/selectors.py`, `apps/screening/services.py` | **TERVERIFIKASI (Lokal + CI PG16)** |
| **P09-02** | **GAGAL** | Isolasi per kasus & per `assigned_school_counselor == user`, eksklusi `DECLINED`, HTTP `403` pada `return_school_support_view`, `can_access_document`, penyelarasan `/guru/dokumentasi-tindak-lanjut/`, **pencegahan pelebaran akses ke rekan satu sekolah maupun akses tersisa mantan konselor pasca `RETURNED`/`REVOKED` (Opus F1)**, serta penggabungan `support_authorization`, `SchoolCopy`, dan seluruh ringkasan `school_follow_ups` tersanitasi pada kasus campuran & multi follow-up di `/guru/indikator-risiko/`. | `apps/screening/selectors.py`, `apps/cases/selectors.py`, `apps/accounts/views.py`, `apps/cases/services.py`, `apps/cases/views.py`, `apps/documentation/services.py` | **TERVERIFIKASI (Lokal + CI PG16 + Browser E2E)** |
| **P09-03** | **LULUS** | Dipertahankan penuh tanpa regresi + diperkuat di jalur manual & bulk import: **`score_screening_record()` dan `commit_import_batch()` selalu mengirim notifikasi keselamatan `PJ_KESWA` untuk seluruh kode skrining `Q8–Q11` `"Ya"` tanpa pemotongan (chunk 5 kode per notifikasi) baik saat modul Q7–Q11 sudah disetujui (`IMMEDIATE_SAFETY_REVIEW`, Opus F2) maupun belum disetujui**, serta input eksplisit `supplemental_indicators_approved` pada formulir manual `/skrining/hasil/`. | `apps/screening/services.py`, `apps/imports/services/committers.py`, `apps/screening/views.py`, `templates/screening/results.html` | **TERVERIFIKASI (Lokal + CI PG16)** |
| **P09-04** | **GAGAL** | `record_screening_encounter()`, impor CSV tanpa kolom responden, dan rekonstruksi arsip tanpa field responden selalu menyimpan `UNSPECIFIED` (tidak pernah menebak `SELF`); `audit_consent_and_age_records` meneruskan `respondent_type` & `min_age` instrumen (0 *false positive*). | `apps/participants/services.py`, `apps/imports/services/staging.py`, `apps/retention/archive_services.py`, `apps/screening/management/commands/audit_consent_and_age_records.py` | **TERVERIFIKASI (Lokal + CI PG16)** |
| **P09-05** | **PARSIAL** | `get_algorithm_age_bounds()` mengunci `AlgorithmVersion` lama pra-Kemenkes 2026 ke rentang `10–18` tahun pasca-upgrade `Instrument.min_age=7` **pada seluruh jalur skoring termasuk bulk import & background worker (`commit_import_batch()`)**. | `apps/screening/services.py`, `apps/imports/services/committers.py` | **TERVERIFIKASI (Lokal + CI PG16 Upgrade)** |
| **P09-06** | **PARSIAL** | Pemulihan arsip melestarikan UUID asli `ReferralRecord` & `FollowUpRecord`, identitas pembuat asli (`created_by`/`uploaded_by`/`changed_by`/`assigned_by`), serta timestamp historis `interpreted_at` & `detected_at`. | `apps/retention/archive_services.py` | **TERVERIFIKASI (Lokal + CI PG16)** |
| **P09-07** | **GAGAL** | `--archive-inventory` *fail-closed* di `backup_crypto.py`, snapshot PostgreSQL konsisten (`REPEATABLE READ` + `pg_export_snapshot()`) di `backup.sh`, dan rollback terpadu penuh (reset schema `public` + DB + `PRIVATE_STORAGE_ROOT` + `ARCHIVE_ROOT` eksplisit hingga Phase 3d) di `restore.sh`. | `apps/retention/backup_crypto.py`, `deploy/scripts/backup.sh`, `deploy/scripts/restore.sh`, `.github/workflows/ci.yml` | **TERVERIFIKASI (Lokal + CI PG16 DR + POSIX FI)** |
| **P09-08** | **GAGAL** | Penguncian lintas-proses `maintenance.lock` dan verifikasi *fail-closed* deletion ledger disatukan langsung di dalam `purge_expired_report_run_files()` (memblokir bypass `POST /retensi/dashboard/`, CLI, dan panggilan langsung). | `apps/retention/purge_services.py`, `apps/retention/management/commands/run_maintenance.py`, `apps/retention/views.py` | **TERVERIFIKASI (Lokal + CI PG16)** |
| **P09-09** | **PARSIAL** | Form otorisasi Guru BK di `templates/cases/detail.html`, kartu ringkasan longitudinal & usia `7–9` vs `10–18` di `templates/analytics/master_dashboard.html`, skenario `ArchiveRecord` DR + `pip-audit` terbaca di `.github/workflows/ci.yml`, Browser E2E Guru BK, serta sinkronisasi penuh dokumen handover & log `local_sqlite/` di paket `dist/v1.0.0-rc.3/`. | `apps/cases/views.py`, `templates/cases/detail.html`, `templates/analytics/master_dashboard.html`, `.github/workflows/ci.yml`, `scripts/browser_e2e_selenium.py`, `docs/FINAL_AUDIT_HANDOVER.md` | **TERVERIFIKASI (Lokal + CI PG16 + Browser E2E)** |

---

## 3. Bukti Eksekusi GitHub Actions CI PostgreSQL 16 + Chrome E2E pada `main` (Run `48704650016`)

- **URL Run:** https://github.com/dexxto-vk/Sijara/actions/runs/48704650016 (`3m45s`, Python `3.11.18`, PostgreSQL 16)
- **Branch / Commit SHA Kode:** `main` / `c5b178ae86cbd2f14d0d5425acef27069a98e3de` (identik dengan `ci_provenance.log`)
- **Bukti Log Bundled:** `sijara_v1.0.0-rc.3_verification_artifacts.zip` (`ci_github_actions_48704650016/` + `local_sqlite/`)

| Gerbang CI / Lokal | Hasil Aktual | Berkas Bukti |
|---|---|---|
| Before/After Reproduksi P09.2 (`285fede` → RC.3) | **8/8 FAILED** pada RC.2 → **18/18 PASSED** pada RC.3 (`test_p09_2_rc3_remediation.py`, termasuk seluruh tes Carbon, Codex, & Opus F1/F2) | `local_sqlite/00_rc2_before_repro.txt`, `local_sqlite/00_rc3_after_repro.txt`, `ci_github_actions_48704650016/logs/pytest_pg16.log` |
| Suite Penuh `pytest -vv` (CI PostgreSQL 16 on `main`) | **175 PASSED, 0 SKIPPED, 0 FAILED** — mencakup 5 tes konkurensi PG16, seluruh tes failure-injection POSIX `restore.sh`, P09.2, P09.3, Carbon, Codex, Opus F1/F2, dan 64/64 MMYS V.1 | `ci_github_actions_48704650016/logs/pytest_pg16.log` |
| DR `T0→T1→T2` PostgreSQL 16 + `ArchiveRecord` | **PASS** (uji negatif missing `ARCHIVE_ROOT` menolak backup; restorasi terisolasi 0 reintroduksi, `expected_archive_count=1`, `CaseDocument` terenkripsi utuh) | `ci_github_actions_48704650016/logs/dr_t0_t1_t2_pg16.log` |
| Upgrade Autentik `v0.8.2 → v1.0.0-rc.3` (PG16) | **PASS** (`64d7e2d → c5b178a`) | `ci_github_actions_48704650016/logs/upgrade_v082_to_candidate.log` |
| Browser E2E Headless Chrome + Selenium (3 viewport) | **PASS** (`overall_passed=true`, **24 checks**, **18 screenshots** termasuk form otorisasi Guru BK & isolasi Guru B satu sekolah) | `ci_github_actions_48704650016/screenshots_p07_3/browser_e2e_report.json` |
| Keamanan & Kualitas (`ruff`, `bandit`, `pip-audit`, `check --deploy`) | **PASS** (`ruff` 0 errors, `bandit` 0 Medium/High/`#nosec`, `pip-audit` `No known vulnerabilities found`, `check --deploy` 0 issues) | `ci_github_actions_48704650016/security/*.log` |
| Benchmark Smoke PostgreSQL 16 (1.000 peserta / 2.000 skrining) | **PASS** (1.000 peserta / 2.000 skrining, cleanup 100%) | `ci_github_actions_48704650016/benchmark/benchmark_pg16_smoke.json` |

---

## 4. Lingkup yang Masih Menunggu Staging / Persetujuan Eksternal

1. **Lingkungan Staging / Infrastruktur:** Pembangunan & runtime citra kontainer (`docker build` / `docker-compose up`) dan benchmark kapasitas penuh PostgreSQL 16 (10.000–100.000 peserta).
2. **Keputusan Kebijakan & Otorisasi Eksternal (Di Luar Kewenangan Teknis):**
   - Penetapan kebijakan retensi metadata baris historis `DECLINED` sesuai DPIA/UU PDP.
   - Validasi institusional kewenangan pengasuh (`CAREGIVER`) untuk kelompok usia 7–9 tahun (Buku Saku Kemenkes 2026 hal. 7–8 vs hal. 11).
   - Sign-off klinis PJ Keswa (`CLINICALLY_APPROVED`) untuk MMYS V.1 6 item inti (7–18 tahun) & aktivasi `ACTIVE_PRODUCTION` terpisah oleh ADMIN.
   - Persetujuan klinis terpisah untuk modul lokal Q7–Q11 (`supplemental_module_approved=False` default).
   - Persetujuan formal `RetentionPolicy.production_purge_approved` (tetap `False` default), pengesahan DPIA/DPO, uji penetrasi eksternal, dan UAT pengguna.

---

## 5. Instruksi Verifikasi untuk Auditor Independen

1. Jalankan `sha256sum -c SHA256SUMS.txt` di `dist/v1.0.0-rc.3/`.
2. Cocokkan `code_commit_sha_verified_by_ci` pada `RELEASE_MANIFEST.json` dengan `git_head` di `ci_github_actions_48704650016/logs/ci_provenance.log` (`c5b178ae86cbd2f14d0d5425acef27069a98e3de`), serta pastikan `docs/FINAL_AUDIT_HANDOVER.md` di `source.zip` identik 100% dengan `dist/v1.0.0-rc.3/FINAL_AUDIT_HANDOVER.md`.
3. Ekstrak `sijara_v1.0.0-rc.3_source.zip` ke direktori bersih dan pastikan nol berkas terlarang (`.env`, `db.sqlite3`, `private_storage/`, `archives/`, `external_governance/`).
4. Tinjau `local_sqlite/` (12/12 identik dengan `verification_logs/`) serta seluruh log CI run `48704650016` (33/33) pada `sijara_v1.0.0-rc.3_verification_artifacts.zip`.
