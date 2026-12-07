# Final Handover & Release Verification — SIJARA P07.1 (`v0.8.1`)

**Versi Rilis:** `v0.8.1` (Patch Release / Security Hardening & Retention Integrity)  
**Baseline:** `v0.8.0` (P07 — Security, QA & Deployment)  
**Tanggal:** 30 November 2026

## Ringkasan Perubahan Utama
1. **P0 #1 — Remediasi MFA & Invalidasi Sesi Per-Pengguna:** Migrasi `accounts.0004`, isolasi secret pending (`pending_secret_encrypted`), daftar pengecualian endpoint MFA eksak (memblokir `/mfa/reset/<id>/` tanpa verifikasi MFA), dan `session_version` per-pengguna sehingga reset MFA hanya mencabut sesi pengguna target.
2. **P0 #2 — Pemisahan Lingkungan Production Purge (Fail-Closed):** `get_authoritative_environment()` membaca `settings.SIJARA_ENVIRONMENT` secara independen dari status simulasi MMYS maupun flag `batch.is_simulation_run`.
3. **P0 #3 & P2 #9 — Benchmark Aman Terisolasi:** `scripts/benchmark_s7.py` mewajibkan `--authorize-benchmark`, menolak `PRODUCTION`/`STAGING`/DB non-terisolasi, memberi tag `--run-id`, mendukung `--dry-run`, cleanup selektif `--confirm-cleanup`, serta melaporkan `psutil` RSS + `tracemalloc` dan latency ORM vs DB vs full HTTP.
4. **P0 #4 — Backup Terenkripsi AES-256-GCM (`SIJARA_BKP_V1`) & Rekonsiliasi Otomatis:** `apps/retention/backup_crypto.py`, 4 kunci kriptografi wajib berbeda di `staging`/`production`, `reconcile_deletions`, dan pembaruan `backup.sh`/`restore.sh`.
5. **P1 #5 — Siklus Arsip & Restorasi Rekonstruksi Penuh:** Penghapusan operasional terkontrol pasca-verifikasi arsip (mempertahankan peserta multi-tahun) serta rekonstruksi penuh `FollowUpCase`, `ScreeningRecord`, `ScreeningResult`, tindak lanjut, rujukan, dan lampiran dari paket arsip terenkripsi.
6. **P1 #6 — Penegakan RBAC Retensi:** `NAKES` bersifat read-only pada `/retensi/arsip/` dan diblokir HTTP 403 pada `/retensi/dashboard/`, `/retensi/kebijakan/`, dan seluruh aksi mutasi POST; pembersihan berkas `ReportRun` kedaluwarsa dipisahkan ke command sistem `purge_expired_reports`.
7. **P1 #7 — Penguatan Supresi `n < 5` & Anti-Rekonstruksi Total:** `summarize_teacher_suppressed_total()` menyamarkan baris total dan kartu ringkasan Portal Guru apabila sel tunggal kecil dapat direkonstruksi, serta mengganti `coordination.active_coordination_count` mentah dengan `school_analytics.active_coordination_display`.
8. **P1 #8 — Pembaruan CI/CD & Browser E2E:** `.github/workflows/ci.yml` kini memicu `main`, `develop`, `pull_request`, tag `v*`, dan `workflow_dispatch`, serta menjalankan PostgreSQL 16 + DR test + Chromium/Selenium Browser E2E (`scripts/browser_e2e_selenium.py`).

## Poin Verifikasi di Lokal Windows & GitHub Actions CI
- Jalankan `python -m pip_audit -r requirements.txt` di lokal Windows dan pastikan job CI hijau di GitHub Actions (`postgres:16-alpine` + Browser E2E Chromium).
- Pastikan `RetentionPolicy.production_purge_approved = False` dan aktivasi produksi MMYS tetap terkunci sebelum persetujuan klinis formal.
