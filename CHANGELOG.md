# Changelog — SIJARA (Sistem Informasi Kesehatan Jiwa)

## [v1.0.0-rc.2] — 2026-12-08 (Remediasi Penuh Temuan Audit Independen P09: P09-01 s.d. P09-09)
- **P09-01 (KRITIS — Persetujuan):** Memperketat parser persetujuan impor (`"Belum bersedia"` / `"Belum setuju"` → `PENDING`, bukan `OBTAINED`), memindahkan `select_for_update()` + reload DB ke sebelum evaluasi kelayakan di `score_screening_record()`, dan mengecualikan hasil berstatus `DECLINED` dari tampilan operasional & ekspor baru sambil mempertahankan retensi historis DB.
- **P09-02 (TINGGI — Privasi Portal Guru):** Menyeragamkan gerbang otorisasi individual (`SchoolCopy` / `AUTHORIZED_SCHOOL_VIEW` / `SchoolSupportAuthorization` aktif) pada `/guru/hasil-skrining/`, pencarian, dan `/guru/indikator-risiko/`.
- **P09-03 (TINGGI — Persetujuan Q7–Q11):** Menegakkan gerbang persetujuan ganda (`algo.supplemental_module_approved` & `screening.supplemental_indicators_approved`) sebelum membuat `RiskIndicator` (tetap mengirim notifikasi keselamatan ke `PJ_KESWA` saat Q8–Q11 positif tanpa otorisasi) dan memisahkan penuh `completion_status` inti Q1–Q6 dari `supplemental_completion_status` Q7–Q11.
- **P09-04 (TINGGI — Jenis Responden):** Mengganti pencocokan substring dengan daftar nilai pasti (`parse_respondent_type_strict`, menolak `"Wali kelas"`), menegakkan kecocokan dua arah usia–responden (7–9 hanya perwakilan, 10–18 hanya mandiri), mencegah koersi diam-diam ke `SELF`, dan meneruskan field responden dari formulir peserta.
- **P09-05 (TINGGI — Migrasi Upgrade 7–18 Tahun):** Menambahkan migrasi data eksplisit `screening.0005_align_mmys_v1_kemenkes_2026_data` yang memperbarui `Instrument.min_age` ke 7–18 tahun, melestarikan riwayat algoritma lama, dan membuat `v1.1-kemenkes2026` berstatus `DRAFT` tanpa mewarisi persetujuan lama.
- **P09-06 (KRITIS — Pemulihan Arsip Lossless):** Memperbaiki restorasi `RiskIndicator` (`algorithm_version_id`), menghentikan restorasi secara *fail-closed* bila versi algoritma asli tidak tersedia, dan menyertakan serialisasi + pemulihan penuh field responden, bukti persetujuan, tujuan skrining ulang, `facility_tier` rujukan (`IGD_RS`), serta `SchoolSupportAuthorization`.
- **P09-07 (TINGGI — Verifikasi Volume Arsip & Rollback Terpadu):** Memblokir backup bila `ArchiveRecord` aktif ada di DB tetapi berkas di `ARCHIVE_ROOT` hilang/kosong, memverifikasi `ArchiveRecord` pada `reconcile_deletions --verify-attachments`, dan menambahkan rollback terpadu (DB + `PRIVATE_STORAGE_ROOT` + `ARCHIVE_ROOT`) pada `deploy/scripts/restore.sh`.
- **P09-08 (TINGGI — Penyatuan Verifikasi Penghapusan Laporan):** Menyatukan penguncian lintas-proses dan verifikasi deletion ledger pada `run_maintenance` dan `purge_expired_reports` melalui `run_locked_verified_report_purge()`.
- **P09-09 (BUKTI — Antarmuka Guru BK, Metrik Longitudinal & Checklist Klinis):** Menghubungkan `authorize_school_support` dan `return_school_support_to_puskesmas` ke rute HTTP/template nyata, menghubungkan `get_longitudinal_screening_metrics` ke dashboard analitik, memperbarui `docs/CLINICAL_VALIDATION_CHECKLIST.md` (6 butir inti + 7–18 tahun), dan menambah suite regresi `tests/test_p09_remediation.py`.

## [v1.0.0-rc.1] — 2026-12-07 (Final Pre-Production Remediation, Kemenkes 2026 Clinical Reference Alignment & Audit Handover Candidate)
- Konsolidasi penuh remediasi **P08.1 (`v0.9.1`)**, **P08.2 (`v0.9.2`)**, dan **P08.3 (`v0.9.3`)** pada satu sumber versi tunggal (`config/version.py`).
- **Addendum Keselarasan Referensi Klinis Kemenkes RI 2026 (`docs/CLINICAL_REFERENCE_VALIDATION_MMYS_2026.md`):**
  - Verifikasi redaksi verbatim 6 pertanyaan inti MMYS V.1 (hal. cetak 11 / PDF 15) dan 3 interpretasi non-diagnostik (hal. cetak 12 / PDF 16).
  - Integrasi fixture independen 64 kombinasi (`tests/fixtures/SIJARA-MMYS-V1-64-kasus-uji.json`) dan uji regresi lintas pure scoring, input manual + DB, impor + bulk commit, background worker, rekalkulasi, dashboard analitik, dan ekspor CSV/XLSX/PDF (`tests/test_p08_addendum_mmys_2026.py`).
  - Penyesuaian kelompok usia 7–18 tahun (`7–9` perwakilan orang tua/wali, `10–18` mandiri, `<7` & `>18` di luar cakupan), pemisahan konseptual & teknis indikator lokal Q7–Q11, penambahan jenis tindak lanjut Paket I/II/Konseling Awal/Pemeriksaan Lanjutan/Rujukan FKTP-FKTL/Kegawatdaruratan, riwayat skrining ulang longitudinal, otorisasi pendampingan Guru BK (`SchoolSupportAuthorization`), stub backlog `ASSIST` & `SDQ`, serta pemisahan 5 tahap otorisasi klinis (`REFERENCE_AVAILABLE` → `PRODUCTION_ACTIVATED`).
- Penyusunan paket serah terima kandidat audit independen (`sijara_v1.0.0-rc.1_source.zip`, `sijara_v1.0.0-rc.1_verification_artifacts.zip`, `sijara_v1.0.0-rc.1_documentation.zip`, `SHA256SUMS.txt`, `RELEASE_MANIFEST.json`, `FINAL_AUDIT_HANDOVER.md`).

## [v0.9.3] — 2026-12-07 (P08.3 — Operational & Infrastructure Readiness)
- **Health & Readiness Endpoints:** Memperbaiki `GET /healthz/` agar bebas tulis/hapus disk per request dan tidak membocorkan metadata lingkungan/versi publik; menambahkan `GET /healthz/ready/` terbatas (`ADMIN` / `X-Sijara-Health-Token`) dengan telemetri DB, storage, `ARCHIVE_ROOT`, backlog worker, heartbeat, maintenance terakhir, deletion ledger, dan penggunaan disk.
- **Container & CI Hardening:** Menambahkan `healthcheck` worker (`worker_heartbeat.json`), rotasi log JSON Docker, konsistensi volume `ARCHIVE_ROOT`, `ENABLE_DJANGO_ADMIN=false` default di staging/production, dan memperbaiki uji DR `.github/workflows/ci.yml` agar menggunakan `upload_case_document()` nyata dan 4 rahasia independen.
- **Dokumentasi Operasional Lengkap:** Melengkapi 23 dokumen operasional, arsitektur, keamanan, DR/rotasi kunci, DPIA, SOP insiden 3x24 jam UU PDP, dan validasi klinis dalam Bahasa Indonesia.

## [v0.9.2] — 2026-12-07 (P08.2 — Security, Privacy, Integrity, Concurrency & Key Rotation)
- **Rotasi Kunci Menyeluruh:** Menambahkan `rotate_crypto_keys` (memanfaatkan `rotate_nik_keys` tanpa duplikasi) dengan `--dry-run`, batch transaksional, idempotensi, dukungan `NIK_HASH_PEPPER_PREVIOUS` & `SIJARA_MASTER_KEY_PREVIOUS`, serta rotasi MFA, `CaseDocument`, `ArchiveRecord`, dan backup historis.
- **Worker Concurrency & Async Staging:** Menambahkan lease, heartbeat, *fencing token*, *stale-job reaper* (`reclaim_stale_import_jobs`), pemulihan crash pasca-commit, staging asinkron berkas besar (>1 MB), dan penjadwalan maintenance anti-starvation pada `run_import_worker`.
- **Integritas Kasus & Arsip:** Menambahkan constraint unik `uq_case_source_screening_episode`, `select_for_update()` pada pembukaan kasus/transfer sekolah/rollback, immutabilitas penuh kasus terarsip (`is_archived=True`), serta pembatasan unduhan paket arsip klinis khusus `ADMIN`/`PJ_KESWA` via POST + justifikasi + `AuditLog`.
- **Privasi Portal Guru & Hardening:** Mengamankan `/guru/indikator-risiko/` (hanya ringkasan `n < 5` dan identitas siswa yang memiliki `SchoolCopy` terotorisasi Puskesmas), menjadikan `AuditEvent` *append-only*, menonaktifkan `/django-admin/` default di staging/production, menambahkan `Cache-Control: no-store, private`, dan pencarian peserta server-side (`/peserta/cari-pilihan/`).

## [v0.9.1] — 2026-12-07 (P08.1 — Critical Remediation, Clinical Safety, Consent & DR)
- **P08-CRIT-01:** Verifikasi terpusat `CaseDocument` terenkripsi `SIJARA_DOC_V1` (`verify_stored_case_document`, `is_encrypted`, `encryption_key_id`, `stored_sha256_hash`) di `reconcile_deletions --verify-attachments`, `restore.sh`, dan `archive_services.py` dengan dukungan previous key, legacy plaintext sah, dan anti-downgrade.
- **P08-CRIT-02:** Penyelarasan kontrak kunci kriptografi (4 rahasia independen di staging/production: `SIJARA_MASTER_KEY`, `BACKUP_ENCRYPTION_KEY`, `DELETION_LEDGER_HMAC_KEY`, `DJANGO_SECRET_KEY`) di Django, `backup_crypto.py`, `deletion_ledger.py`, `backup.sh`, `restore.sh`, dan `.env.example`.
- **P08-CRIT-03:** Isolasi algoritma klinis `PRODUCTION` (`assert_algorithm_authorized_for_scoring`), memblokir `ACTIVE_SIMULATION`/`DRAFT`/`DEACTIVATED`/mismatch instrumen/same-user approval, dan menambah `rules_integrity_hash`.
- **P08-CRIT-04:** Memblokir pembuatan/restorasi arsip dengan lampiran hilang, ZIP slip, atau duplikat anggota ZIP; menjaga enkripsi lampiran, rantai multi-versi dokumen, dan rollback berkas atomik saat gagal.
- **Consent, Usia Klinis, `ARCHIVE_ROOT` & Verify-Before-Delete:** Sensor Q1–Q11 `DECLINED` sejak staging, tahan `UNKNOWN`, audit `audit_consent_and_age_records`, validasi usia klinis `Participant.dob` (`10–18 tahun`), konsistensi `ARCHIVE_ROOT`, dan *verify-before-delete* + `maintenance.lock` pada `run_maintenance`.

## [v0.9.0] — 2026-12-07 (Security, Integrity, Async Bulk Import & Operational Hardening — Phase 1–4)
### Keamanan & Privasi (Phase 1)
- **Parser Persetujuan (Consent) & Gerbang Skoring:** Memperbaiki urutan deteksi penolakan (`tidak bersedia`, `tidak setuju`, `menolak`, `tidak`, `declined`) sebelum kata afirmatif dengan batas kata (`\b`), serta memblokir skoring otomatis/langsung bila `consent_status == DECLINED`.
- **Proteksi Brute-Force Auth & MFA:** Menambahkan `TRUSTED_PROXY_COUNT` pada `_client_ip`, mengunci rate-limit MFA strictly per `user.id` (tahan rotasi `X-Forwarded-For`), menambahkan rate-limit login per akun, membuat `record_rate_limit_hit` atomik (`cache.add` + `cache.incr`), memakai `hmac.compare_digest` untuk OTP, dan menjaga secret pending pada `GET /mfa/daftar/` agar QR code tidak rusak saat refresh.
- **Privasi Portal Guru & Anti-XSS:** Menghapus kolom kategori klinis per siswa (`Ansietas`/`Depresi`) dari tabel Portal Guru untuk menutup celah rekonstruksi `n < 5` dan inferensi Q7–Q11, serta mengganti seluruh `|safe` JSON chart dengan `json_script` Django.
- **Persistensi Volume Docker:** Memasang volume persisten terpisah `sijara_archives` (`/data/archives`) dan `sijara_external_governance` (`/data/external_governance`) di `deploy/docker-compose.yml` dan `deploy/Dockerfile`.

### Integritas Data & Penyimpanan Privat (Phase 2)
- **Rollback & Deduplikasi Impor:** Memperbaiki `rollback_import_batch` agar memeriksa `FollowUpCase` secara langsung dan membersihkan `RiskIndicator`/`ScoringExecution`/`ScreeningResult` sebelum menghapus `ScreeningRecord`, menangani duplikat NIK dalam berkas `SCREENING_RESULTS`, dan menyamarkan NIK 16 digit yang belum terpetakan di staging tanpa merusak kolom non-NIK.
- **Enkripsi Dokumen Kasus & Audit Unduhan:** Mengenkripsi berkas `CaseDocument` di disk menggunakan AES-256-GCM (`SIJARA_DOC_V1:`), mencatat `AuditLog` (`document.downloaded`) pada setiap unduhan, memakai `resolve_safe_private_path` + `FileResponse` RFC 5987, memvalidasi FK lintas kasus, membatasi piksel gambar 25 MP, dan menghapus pemotongan diam-diam 250 baris pada ekspor PDF.

### Performa, Refactoring Modular & Worker Latar Belakang (Phase 3)
- **Paket Modular `apps/imports/services/`:** Memecah modul impor 1.260 baris menjadi `parsers.py`, `mapping.py`, `staging.py`, `committers.py`, `rollback.py`, dan `jobs.py` dengan re-export penuh.
- **Eliminasi N+1 & Bulk ORM:** Menambahkan `IdSequence.next_range`, preload `SchoolLookup` & `_BatchParticipantMatcher`, `bulk_create`/`bulk_update`, 1 `AuditLog` ringkasan per batch, optimasi `_sum_effective_targets` (2 query), dan paginasi 25 baris/halaman pada Portal Guru.
- **Worker Antrean Berbasis DB & HTMX Polling:** Menambahkan model `ImportJob` (`imports.0006`), management command `run_import_worker`, endpoint `/import/<batch_id>/status/` dengan HTMX polling 2 detik, dan service `worker` di `deploy/docker-compose.yml`.

### Operasional & Repositori (Phase 4)
- **Hybrid HKDF Master Key (`config/settings/crypto_keys.py`):** Mendukung 1 `SIJARA_MASTER_KEY` (>= 32 karakter) untuk menurunkan 6 subkunci terpisah via RFC 5869 HKDF-SHA256 sambil mempertahankan kompatibilitas penuh override 5 kunci terpisah.
- **Pemeliharaan Rutin Terjadwal:** Menambahkan `python manage.py run_maintenance` (pembersihan berkas `ReportRun` kedaluwarsa + verifikasi deletion ledger) dengan jadwal berkala bawaan di `run_import_worker`.
- **Kerapihan Deploy, Dependensi & Dokumentasi:** Memisahkan `requirements-dev.txt` dari `requirements.txt` produksi, memindahkan `collectstatic` ke tahap build `Dockerfile`, menyinkronkan `.env.example`/`README.md`, serta mengarsipkan 28 laporan sprint historis S1–S7 ke `docs/archive/`.

## [v0.8.2] — 2026-12-01 (P07.2 — Final Security Remediation, Concurrency Hardening & Release Acceptance)
### Diperbaiki & Diperkeras
- **UI/UX Collapsible Accordion Sidebar (`templates/base.html`, `static/css/sijara.css`, `static/js/sidebar.js`):** Mendesain ulang navigasi Portal Puskesmas menjadi 6 grup akordeon lipat (Dashboard Utama langsung aktif + 5 grup *single-open* dengan ikon Lucide inline, *auto-expand* pada halaman aktif, aksesibilitas keyboard/ARIA, serta *drawer* responsif mobile `<768px` tanpa mengubah rute maupun RBAC; Portal Sekolah tetap terisolasi).
- **P1 #1 External Tamper-Evident Deletion Ledger & Checkpoint:** `apps/retention/deletion_ledger.py` (JSONL append-only di luar dump DB, HMAC-SHA256 dengan kunci ke-5 `DELETION_LEDGER_HMAC_KEY`, `prev_hash` chaining, checkpoint independen anti-truncation); `reconcile_deletions` fail-closed pada HMAC, urutan, checkpoint, dan SHA-256 `DeletionManifest` (menolak hash dummy `"0"*64`).
- **P1 #2 Fail-Closed Restore Validation:** `deploy/scripts/restore.sh` menghapus default `STAGING`, mewajibkan `SIJARA_ENVIRONMENT` eksplisit (case-insensitive), menampilkan & memverifikasi identitas DB target, mewajibkan `--confirm-destructive-restore`, serta memblokir `PRODUCTION` secara default (memerlukan `--production-approval-file` bertanda tangan HMAC).
- **P1 #3 & P2 #8 Strict Benchmark Allowlist & Real Export Metrics:** `scripts/benchmark_s7.py` memakai allowlist eksplisit `BENCHMARK_ALLOWED_DATABASES` (`engine`, `host`, `name`), mewajibkan `--authorize-benchmark` & `--run-id`, mewajibkan `--confirm-cleanup`, serta mengukur ekspor CSV & XLSX nyata (durasi, ukuran, memori) terpisah dari `psutil` RSS, ORM, DB, dan full HTTP.
- **P1 #4 & #5 PostgreSQL Row-Level Concurrency Hardening:** `select_for_update()` + atomic conditional updates pada `MFADevice`, `MFARecoveryCode`, `RetentionBatch`, dan `ScreeningRecord` (order deterministik `id`), terverifikasi lewat `tests/test_p07_2_concurrency_pg.py` (`TransactionTestCase` multi-thread).
- **P2 #6 Complementary Suppression Semantics:** Memisahkan label primer `1–4` (`"<5 (disamarkan demi privasi)"`) dari label komplementer netral (`"Disamarkan demi privasi"` — tidak pernah `<5` untuk nilai `>= 5` seperti `12`), diuji dengan data MMYS sintetis nyata.
- **P2 #7 & #9 Browser E2E 3 Viewport & CI Artifacts:** `scripts/browser_e2e_selenium.py` menegakkan viewport presisi `1366×768`, `768×1024`, dan `390×844` via CDP + verifikasi JS dan menangkap 10+ screenshot sintetis; `.github/workflows/ci.yml` menjalankan uji PostgreSQL 16 (regresi, konkurensi, DR `T0→T1→T2` dua-DB, benchmark smoke, Browser E2E) serta mengunggah artefak (`retention-days: 14`).

## [v0.8.1] — 2026-11-30 (P07.1 — Security Remediation, Retention Integrity & Release Verification)
### Diperbaiki & Diperkeras
- **P0 #1 MFA Bypass & Enrollment Security:** Migrasi `accounts.0004` (`pending_secret_encrypted`, `pending_key_id`, `pending_created_at`, `session_version`, `mfa_session_invalidated_at`); pengecualian endpoint MFA eksak (memblokir `/mfa/reset/<id>/` tanpa verifikasi MFA); invalidasi sesi per-pengguna via `session_version` tanpa menghapus sesi pengguna lain.
- **P0 #2 Pemisahan Lingkungan Production Purge (Fail-Closed):** `get_authoritative_environment()` membaca `SIJARA_ENVIRONMENT` secara independen dari status simulasi MMYS dan `batch.is_simulation_run`.
- **P0 #3 & P2 #9 Benchmark Aman Terisolasi:** `scripts/benchmark_s7.py` mewajibkan `--authorize-benchmark`, menolak `PRODUCTION`/`STAGING`/DB non-terisolasi, menambahkan `--run-id`, `--dry-run`, cleanup selektif `--confirm-cleanup`, serta metrik `psutil` RSS + `tracemalloc` dan latency ORM vs DB vs full HTTP.
- **P0 #4 Backup Terenkripsi (`SIJARA_BKP_V1`) & Rekonsiliasi Otomatis:** `apps/retention/backup_crypto.py` (AES-256-GCM + `BACKUP_ENCRYPTION_KEY` terpisah sebagai kunci ke-4 di `staging`/`production`), `reconcile_deletions`, dan pembaruan `deploy/scripts/{backup.sh,restore.sh}`.
- **P1 #5 Siklus Arsip & Restorasi Rekonstruksi Penuh:** Penghapusan operasional terkontrol pasca-verifikasi arsip (mempertahankan peserta multi-tahun) dan rekonstruksi penuh `FollowUpCase`, `ScreeningRecord`, `ScreeningResult`, tindak lanjut, rujukan, serta lampiran dari paket arsip terenkripsi.
- **P1 #6 Penegakan RBAC Retensi:** `NAKES` read-only pada `/retensi/arsip/` dan HTTP 403 pada `/retensi/dashboard/`, `/retensi/kebijakan/`, serta seluruh mutasi POST; pembersihan `ReportRun` kedaluwarsa dipisahkan ke command sistem `purge_expired_reports`.
- **P1 #7 Supresi `n < 5` & Anti-Rekonstruksi Total:** `summarize_teacher_suppressed_total()` menyamarkan baris total dan kartu ringkasan Portal Guru apabila sel tunggal kecil dapat direkonstruksi.
- **P1 #8 CI/CD & Browser E2E Nyata:** `.github/workflows/ci.yml` memicu `main`, `develop`, `pull_request`, tag `v*`, dan `workflow_dispatch` dengan PostgreSQL 16, uji DR terenkripsi, dan Chromium/Selenium Browser E2E (`scripts/browser_e2e_selenium.py`).

## [0.8.0] — 2026-11-30 (P07 / Stage S7: Security, QA & Deployment)
### Added
- **Privileged TOTP MFA (RFC 6238)** untuk peran `ADMIN` dan `PJ_KESWA` (`apps/accounts/mfa.py`, model `MFADevice` & `MFARecoveryCode`, migrasi `accounts.0003`) dengan `pyotp==2.9.0`, enkripsi rahasia AES-256-GCM memakai `MFA_ENCRYPTION_KEY` terpisah + rotasi kunci, 8 kode pemulihan *single-use* ter-hash, proteksi *anti-replay*, rate-limit HTTP 429, reset administratif berjustifikasi, dan `PrivilegedMFAEnforcementMiddleware` tanpa celah bypass endpoint.
- **Pemisahan Konfigurasi Lingkungan Penuh:** `config/settings/{base,local,simulation,staging,production,test}.py` dengan `REQUIRE_PRIVILEGED_MFA` (`False` di local/simulation, `True` di staging/production), validasi pemisahan 3 kunci kriptografi, dan `DatabaseCache` bersama untuk multi-worker rate limiting.
- **Security Hardening & Zero External CDN:** `SecurityHeadersAndCSPMiddleware` (CSP ketat dengan cryptographic nonce per-request), aset lokal penuh (Bootstrap 5.3.3, HTMX 2.0.4, Chart.js 4.4.7), `apps/core/security.py` (validasi *open redirect*, *path traversal*, *magic-bytes* impor), dan endpoint `/healthz/`.
- **Deployment & CI/CD:** `deploy/Dockerfile` non-root Gunicorn + WhiteNoise (khusus static), `deploy/docker-compose.yml` (PostgreSQL 16 + volume persisten `sijara_private_storage`), `deploy/entrypoint.sh`, `deploy/scripts/{backup.sh,restore.sh}` ber-checksum SHA-256, dan `.github/workflows/ci.yml` (PostgreSQL 16, Ruff, Bandit, pip-audit, `check --deploy`, pytest).
- **QA & Benchmark:** Suite uji S7 (`tests/test_p07_s7_security_mfa_e2e.py`, total 68/68 lulus pada SQLite & PostgreSQL 15.20), skrip benchmark deterministik `scripts/benchmark_s7.py` (teruji hingga 50.000 peserta / 100.000 skrining), 6 tangkapan layar responsif (`docs/screenshots_s7/`), dan paket dokumentasi operasional lengkap.

## [0.7.0] — 2026-11-30 (P06 / Stage S6: Data Retention, Archive & Governance Engine)
- Menambahkan modul `apps/retention`: enkripsi arsip AES-256-GCM terpisah (`ARCHIVE_ENCRYPTION_KEY`), retensi 2 tahun kalender, `LegalHold`, ekspor SHA-256, purge 2 lapis (`production_purge_approved=False`), restorasi terkendali, retensi file `ReportRun` (7d/90d), dan `DeletionManifest`.

## [0.6.0] — 2026-11-30 (P05 / Stage S5: Analytics, Dashboard & Reporting Engine)
- Menambahkan `apps/analytics`, Chart.js 4.4.7 lokal, proteksi `n < 5` + *complementary suppression* backend, 3 mode denominator cakupan, Custom Report Builder, dan `ReportRun` *immutable*.

## [0.5.0] — 2026-11-30 (P04 / Stage S4: Case Tracking & Documentation Management)
- Menambahkan `apps/cases`, `apps/documentation`, dan `apps/notifications` dengan lampiran privat, salinan sekolah tersanitasi, rujukan, dan ekspor kasus terkendali.

## [0.4.0] — 2026-11-30 (P03 / Stage S3: Clinical Scoring Engine — MMYS 10–18)
- Menambahkan `apps/screening` dengan 5-stage governance lifecycle, validasi 8 pola ansietas + 8 pola depresi + Q7–Q11, dan isolasi Portal Guru.

## [0.3.1] — 2026-11-30 (P02 / P02.1: Master Data, Smart Import & Hardening)
- Menambahkan `apps/participants` & `apps/imports` dengan enkripsi NIK AES-256-GCM, duplikasi 4-tier, dan rollback berbasis efek DB.

## [0.2.0] — 2026-11-30 (P01 / Stage S1: Foundation, Auth & RBAC)
- Fondasi Django 5.2 LTS, 4 peran RBAC, persetujuan Admin, master sekolah, dan `AuditLog`.
