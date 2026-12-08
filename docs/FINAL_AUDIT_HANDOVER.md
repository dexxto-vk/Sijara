# SIJARA — Final Independent Audit Handover (`v1.0.0-rc.3`)

- **Aplikasi:** SIJARA (Sistem Informasi Kesehatan Jiwa — Puskesmas Kecamatan Cilandak)
- **Kandidat Audit:** `v1.0.0-rc.3` (remediasi penuh pasca Audit Independen P09.2 atas `v1.0.0-rc.2` / `285fede8dc12aa2b7d6c9138362bb54c3430b2ee`)
- **Baseline Awal (`main`):** `v0.9.0` (commit `2a2a7a6a19ab2ab13df92b36be32e9624f963847`; tidak dimodifikasi)
- **Baseline RC.2 Sebelumnya (`remediation/p08-rc1`):** `v1.0.0-rc.2` (commit `285fede8dc12aa2b7d6c9138362bb54c3430b2ee`; `sijara_v1.0.0-rc.2_source.zip` SHA-256 `78e7ad95d8530715b22d8f24c7bfe0104e901c27feffae3a7c04cd4df2f534fb`; tidak dimodifikasi)
- **Branch Remediasi RC.3:** `remediation/p09-rc3` (belum di-push, belum di-merge ke `main`, belum dibuat tag publik)
- **Status Rekomendasi:** **`SIAP AUDIT ULANG (MENUNGGU RUN CI POSTGRESQL 16 PADA RC.3)`**
- **Pernyataan Tata Kelola:** Kandidat ini **belum** dideklarasikan *siap produksi*. Seluruh gerbang lokal SQLite, keamanan statis, dan reproduksi sebelum/sesudah P09.2 (8/8 gagal pada RC.2 → 8/8 lulus pada RC.3; total 147 lulus, 7 skipped PG16/POSIX, 0 gagal) telah lulus pada RC.3. Namun pembuktian PostgreSQL 16 (konkurensi 5 tes, DR `T0→T1→T2` dengan `ArchiveRecord`, upgrade `v0.8.2 → v1.0.0-rc.3`, Browser E2E Chrome/Selenium, `docker build`, dan benchmark kapasitas 10k–100k) **belum dijalankan pada commit RC.3** dan log CI RC.2 lama **tidak digunakan ulang** untuk mensertifikasi RC.3. Otorisasi klinis PJ Keswa, aktivasi produksi terpisah oleh ADMIN, penetapan kebijakan DPO/UU PDP, dan persetujuan `production_purge_approved` tetap menjadi prasyarat non-teknis sebelum produksi.

---

## 1. Jejak Tahapan & Baseline Versi

| Tahap | Versi | Branch / Commit | Catatan |
|---|---|---|---|
| Baseline | `v0.9.0` | `main` (`2a2a7a6`) | Utuh, tidak tersentuh |
| Remediasi P08.1–P08.3 + Addendum 2026 | `v1.0.0-rc.1` | `remediation/p08-rc1` (`3c6ae57`) | Diaudit pada P09 |
| Remediasi P09 | `v1.0.0-rc.2` | `remediation/p08-rc1` (`285fede`) | Diaudit pada P09.2 (5 GAGAL, 3 PARSIAL, 1 LULUS) |
| **Remediasi P09.2 (Kandidat Ini)** | **`v1.0.0-rc.3`** | **`remediation/p09-rc3`** | **Menutup seluruh 5 GAGAL + 3 PARSIAL; menjaga P09-03 & 64/64 MMYS** |

---

## 2. Matriks Ketertelusuran Remediasi Audit P09.2 (`285fede` → `v1.0.0-rc.3`)

| ID Temuan | Vonis P09.2 (RC.2) | Akar Masalah yang Diperbaiki pada RC.3 | Berkas Diubah | Bukti Sebelum/Sesudah & Regresi | Status RC.3 |
|---|---|---|---|---|---|
| **P09-01** | **GAGAL** | Menghapus fallback regex longgar `_CONSENT_OBTAINED_RE` pada `staging.py`; hanya menerima allowlist eksak `_CONSENT_OBTAINED_EXACT` untuk `OBTAINED`; memperluas negasi informal (`tak`/`nggak`/`enggak`/`gak`/`ga`/`ndak`/`bukan`/`jangan` + `bersedia`/`setuju`/`mau`) → `DECLINED`; menahan frasa ambigu (`Kurang setuju`, `Ya atau nanti`, `Ya / Tidak`) & kosong → `UNKNOWN`. | `apps/imports/services/staging.py` | `00_rc2_before_repro.txt` (FAIL) → `00_rc3_after_repro.txt` (`test_rc3_p09_01_*` PASS) + `test_p09_remediation.py` + `test_p0_hotfixes.py` | `TERVERIFIKASI LOKAL` |
| **P09-02** | **GAGAL** | Mengganti cakupan tingkat peserta menjadi `authorized_teacher_case_ids(user)` & `authorized_teacher_screening_ids(user)` terikat ke `assigned_school_counselor == user` dengan eksklusi `DECLINED`; memblokir Guru B satu sekolah tanpa penugasan dari `/guru/hasil-skrining/`, `/guru/indikator-risiko/`, dan `POST` `cases:return_school_support` (kini HTTP `403`, tidak lagi menelan `PermissionDenied`). | `apps/screening/selectors.py`, `apps/accounts/views.py`, `apps/cases/services.py`, `apps/cases/views.py` | `00_rc2_before_repro.txt` (FAIL) → `00_rc3_after_repro.txt` (`test_rc3_p09_02_*` PASS) + `test_p09_remediation.py` | `TERVERIFIKASI LOKAL` (E2E browser menunggu CI) |
| **P09-03** | **LULUS** | Dipertahankan penuh tanpa regresi: 4 kombinasi persetujuan Q7–Q11 (`algo.supplemental_module_approved` × `screening.supplemental_indicators_approved`), isolasi `completion_status` inti Q1–Q6, dan notifikasi keselamatan PJ Keswa. | Tidak diubah (terjaga) | `08_mmys64_and_p09_regression.txt` (`test_p09_03_*` PASS) | `TERVERIFIKASI LOKAL` |
| **P09-04** | **GAGAL** | Menghapus tebakan diam-diam `SELF` pada `record_screening_encounter()` bila `respondent_type=None` (selalu tersimpan `UNSPECIFIED` dan ditahan dari skoring); meneruskan `respondent_type` & `min_age` instrumen pada `audit_consent_and_age_records` (0 *false positive*). | `apps/participants/services.py`, `apps/screening/management/commands/audit_consent_and_age_records.py` | `00_rc2_before_repro.txt` (FAIL) → `00_rc3_after_repro.txt` (`test_rc3_p09_04_*` PASS) + fixture tes lama diselaraskan secara eksplisit | `TERVERIFIKASI LOKAL` |
| **P09-05** | **PARSIAL** | Menambahkan batas usia per versi algoritma `get_algorithm_age_bounds()` di `apps/screening/services.py` agar `AlgorithmVersion` lama pra-Kemenkes 2026 tetap terkunci `10–18` tahun dan tidak pernah melebar menyekor anak usia 7–9 tahun pasca-upgrade `Instrument.min_age=7`. | `apps/screening/services.py` | `00_rc2_before_repro.txt` (FAIL) → `00_rc3_after_repro.txt` (`test_rc3_p09_05_*` PASS) | `TERVERIFIKASI LOKAL` (upgrade PG16 menunggu CI) |
| **P09-06** | **PARSIAL** | Mempertahankan UUID asli `ReferralRecord` & `FollowUpRecord`, identitas pembuat asli (`created_by`, `uploaded_by`, `changed_by`, `assigned_by` tanpa menimpa dengan akun perestorasi), serta timestamp historis `ScreeningResult.interpreted_at` dan `RiskIndicator.detected_at`. | `apps/retention/archive_services.py` | `00_rc2_before_repro.txt` (FAIL) → `00_rc3_after_repro.txt` (`test_rc3_p09_06_*` PASS) | `TERVERIFIKASI LOKAL` |
| **P09-07** | **GAGAL** | Menambahkan `--archive-inventory` *fail-closed* pada `backup_crypto.py` (CLI & fungsi, cross-check keberadaan + SHA-256 pada `encrypt` & `verify` meskipun `--archive-dir` tidak diisi, tidak lagi menelan error DB), mengekspor inventaris PostgreSQL *fail-closed* di `backup.sh`, menghapus `|| true` pada `pg_dump` pra-promosi di `restore.sh`, serta mempertahankan `PREV_*_BAK` sampai Phase 3d lolos dengan rollback terpadu bila Phase 3d gagal. | `apps/retention/backup_crypto.py`, `deploy/scripts/backup.sh`, `deploy/scripts/restore.sh`, `.github/workflows/ci.yml` | `00_rc2_before_repro.txt` (FAIL) → `00_rc3_after_repro.txt` (`test_rc3_p09_07_*` PASS) | `TERVERIFIKASI LOKAL — MENUNGGU CI PG16` |
| **P09-08** | **GAGAL** | Memindahkan `ledger_file_lock(maintenance.lock)` dan verifikasi *fail-closed* deletion ledger langsung ke dalam `purge_expired_report_run_files()` (`apps/retention/purge_services.py`), mendelegasikan `run_locked_verified_report_purge()` ke sana, sehingga `POST /retensi/dashboard/` (`action=purge_expired_reports`), CLI, dan pemanggilan langsung semuanya terblokir saat ledger rusak/hilang. | `apps/retention/purge_services.py`, `apps/retention/management/commands/run_maintenance.py`, `apps/retention/views.py` | `00_rc2_before_repro.txt` (FAIL) → `00_rc3_after_repro.txt` (`test_rc3_p09_08_*` PASS) | `TERVERIFIKASI LOKAL` |
| **P09-09** | **PARSIAL** | Menambahkan form otorisasi pendampingan Guru BK pada `templates/cases/detail.html` (konteks `school_counselors` & `school_support_authorizations` di `apps/cases/views.py`), merender kartu ringkasan longitudinal & kelompok usia `7–9` vs `10–18` pada `templates/analytics/master_dashboard.html`, menambahkan skenario `ArchiveRecord` nyata & `pip-audit` terbaca pada `.github/workflows/ci.yml`, dan menambah alur E2E Guru BK pada `scripts/browser_e2e_selenium.py`. | `apps/cases/views.py`, `templates/cases/detail.html`, `templates/analytics/master_dashboard.html`, `.github/workflows/ci.yml`, `scripts/browser_e2e_selenium.py` | `00_rc2_before_repro.txt` (FAIL) → `00_rc3_after_repro.txt` (`test_rc3_p09_09_*` PASS) | `TERVERIFIKASI LOKAL` (E2E browser menunggu CI) |

---

## 3. Hasil Pengujian & Gerbang Kualitas Aktual pada `v1.0.0-rc.3` (Lingkungan Lokal)

Versi alat uji (`00_tool_versions.txt`):
- **Python:** `3.15.2` (Windows via WSL2) | **Django:** `5.2.19` | **pytest:** `9.2.0` | **Ruff:** `0.17.6` | **Bandit:** `1.9.4` | **pip-audit:** `2.10.1`

Seluruh log di bawah dihasilkan **baru** langsung dari kode `v1.0.0-rc.3` (100% data sintetis; nol log RC.2 yang dipakai ulang):

| Gerbang Kualitas | Perintah | Exit Code | Hasil Aktual | Berkas Log |
|---|---|---|---|---|
| Reproduksi Sebelum Perbaikan (RC.2 `285fede`) | `pytest -vv tests/test_p09_2_rc3_remediation.py` (pada commit `285fede`) | `1` | **8 FAILED, 0 passed** (membuktikan seluruh 8 temuan P09.2 nyata) | `00_rc2_before_repro.txt` |
| Verifikasi Sesudah Perbaikan (RC.3) | `pytest -vv tests/test_p09_2_rc3_remediation.py` | `0` | **8 PASSED, 0 failed** (8,16 dtk) | `00_rc3_after_repro.txt` |
| Suite Penuh Pytest (SQLite Lokal) | `pytest -vv` | `0` | **147 PASSED, 7 SKIPPED (PG16/POSIX), 0 failed** (20,84 dtk) | `01_pytest_full.txt` |
| MMYS V.1 64 Kombinasi + P09 Regression | `pytest -vv tests/test_p08_addendum_mmys_2026.py tests/test_p09_remediation.py` | `0` | **8 PASSED, 0 failed** (64/64 pure/manual/import/bulk/worker/recalc/DB/dashboard/CSV/XLSX/PDF + P09-03) | `08_mmys64_and_p09_regression.txt` |
| Django System Check | `python manage.py check` | `0` | **0 issues** | `02_django_check.txt` |
| Migration Drift Check | `python manage.py makemigrations --check --dry-run` | `0` | **No changes detected** | `03_migration_drift.txt` |
| Production Deploy Check (4 rahasia independen) | `DJANGO_SETTINGS_MODULE=config.settings.production ... manage.py check --deploy --fail-level WARNING` | `0` | **0 issues (0 silenced)** | `04_check_deploy.txt` |
| Linter (Ruff) | `python -m ruff check apps config tests scripts` | `0` | **All checks passed!** | `05_ruff.txt` |
| Static Security (Bandit) | `python -m bandit -r apps config -ll -x "*/migrations/*"` | `0` | **0 Medium, 0 High, 0 `#nosec`** (19.087 LOC) | `06_bandit.txt` |
| Dependency Audit (`pip-audit`) | `python -m pip_audit -r requirements.txt` | `0` | **No known vulnerabilities found** | `07_pip_audit.txt` |
| Benchmark Smoke SQLite (1.000 peserta / 2.000 skrining) | `scripts/benchmark_s7.py --authorize-benchmark --run-id RC3SQL --confirm-cleanup --scales 1000 --encounters-per-participant 2` | `0` | **PASS** (1.334,2 rows/s, peak 16,69 MB, cleanup 100%; bukan pengganti PG16) | `09_benchmark_sqlite_1000.json` |

---

## 4. Lingkup yang BELUM DIUJI pada RC.3 (`PENDING CI / STAGING`)

Item berikut **belum dijalankan pada commit RC.3** karena Docker Desktop offline di host lokal dan PostgreSQL 16/Chrome CI berjalan di GitHub Actions:

1. **7 Tes Terlewati Lokal (PostgreSQL 16 & POSIX Shell):**
   - 5 tes konkurensi PostgreSQL 16 di `tests/test_p07_2_concurrency_pg.py`
   - 2 tes POSIX `deploy/scripts/restore.sh` di `tests/test_p07_2_remediation.py` dan `tests/test_p07_3_remediation.py`
2. **Simulasi DR PostgreSQL 16 End-to-End pada RC.3:** `backup.sh` + `ArchiveRecord` nyata + tes negatif missing `ARCHIVE_ROOT` + `restore.sh` termasuk kegagalan pra-promosi & rollback Phase 3d (`.github/workflows/ci.yml` telah diperbarui untuk menjalankannya saat push diotorisasi).
3. **Upgrade Autentik `v0.8.2 → v1.0.0-rc.3` pada PostgreSQL 16:** Menunggu eksekusi CI pada commit RC.3.
4. **Browser E2E Real Headless Chrome + Selenium pada RC.3:** Termasuk skenario baru otorisasi Guru BK di `/kasus/<id>/`, isolasi Guru B satu sekolah di `/guru/indikator-risiko/`, dan tampilan metrik longitudinal di `/analitik/dashboard/`.
5. **Container Image Build & Runtime (`docker build` / `docker-compose up`):** Menunggu lingkungan dengan daemon Docker aktif.
6. **Benchmark Kapasitas Penuh PostgreSQL 16 (10.000–100.000 peserta):** Baru dijalankan smoke test SQLite 1.000 peserta secara lokal.

---

## 5. Keputusan Kebijakan & Persetujuan Eksternal (Di Luar Kewenangan Teknis)

Sebelum operasional produksi, pihak Puskesmas Kecamatan Cilandak / Dinas Kesehatan / PJ Keswa / DPO wajib menetapkan:

1. **Kebijakan Retensi Data `DECLINED` Historis:** Saat ini RC.3 menyensor Q1–Q11 pada staging & skrining `DECLINED`, memblokir skoring, dan mengecualikan dari tampilan operasional & ekspor baru, namun mempertahankan metadata baris historis (`ImportRow` & `ScreeningRecord` terenkripsi/tersensor). Institusi perlu memutuskan apakah retensi metadata ini memadai atau diperlukan kebijakan *hard purge* khusus `DECLINED` sesuai DPIA/UU PDP.
2. **Validasi Institusional Peran Pengasuh (`CAREGIVER`, usia 7–9 tahun):** Buku Saku Kemenkes 2026 hal. 11 menyebut orang tua/wali sedangkan diagram alur hal. 7–8 juga menyebut pengasuh; kewenangan `CAREGIVER` memerlukan penetapan SOP institusi.
3. **Sign-Off Klinis & Aktivasi Algoritma Produksi:** Validasi manual + *sign-off* PJ Keswa (`CLINICALLY_APPROVED`) untuk MMYS V.1 6 item inti (7–18 tahun) diikuti aktivasi terpisah oleh ADMIN (`PRODUCTION_ACTIVATED`). Tidak ada algoritma produksi yang diaktifkan pada paket RC.3 ini.
4. **Persetujuan Terpisah Modul Indikator Keselamatan Lokal Q7–Q11:** Flag `AlgorithmVersion.supplemental_module_approved` default `False`; penggunaan operasional Q7–Q11 memerlukan referensi & persetujuan klinis tersendiri.
5. **Tata Kelola Retensi & UU PDP:** `RetentionPolicy.production_purge_approved` tetap `False` secara default; pengesahan DPIA formal, penetapan DPO, peninjauan SOP insiden 3×24 jam, uji penetrasi eksternal, dan UAT pengguna tetap wajib sebelum *go-live*.

---

## 6. Instruksi Verifikasi untuk Auditor Independen

1. Jalankan `sha256sum -c SHA256SUMS.txt` di direktori `dist/v1.0.0-rc.3/`.
2. Cocokkan `commit_sha`, `base_commit_sha`, `rc2_commit_sha`, dan daftar berkas pada `RELEASE_MANIFEST.json`.
3. Ekstrak `sijara_v1.0.0-rc.3_source.zip` ke direktori bersih; pastikan tidak ada `.env`, `db.sqlite3`, `private_storage/`, `archives/`, `external_governance/`, maupun data pasien asli.
4. Bandingkan `00_rc2_before_repro.txt` (8/8 gagal pada RC.2 `285fede`) dengan `00_rc3_after_repro.txt` (8/8 lulus pada RC.3) di dalam `sijara_v1.0.0-rc.3_verification_artifacts.zip`.
5. Setelah branch `remediation/p09-rc3` di-push oleh pemilik repositori, verifikasi hasil hijau GitHub Actions CI PostgreSQL 16 (termasuk 7 tes PG16/POSIX, DR `ArchiveRecord`, dan Browser E2E Guru BK) atas commit SHA RC.3 yang identik.
