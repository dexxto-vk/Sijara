# Changelog — SIJARA (Sistem Informasi Kesehatan Jiwa)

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
