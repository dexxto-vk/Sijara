# Laporan Remediasi Keamanan & Integritas Retensi — SIJARA P07.1 (`v0.8.1`)

**Tanggal:** 30 November 2026  
**Baseline:** `v0.8.0` (P07 — Security, QA & Deployment)  
**Target Rilis:** `v0.8.1` (Patch Release / Security Hardening & Bug Fixes)

## Ringkasan Remediasi (Seluruh 9 Temuan Audit)

| ID | Prioritas | Temuan Audit `v0.8.0` | Status `v0.8.1` | Modul / Berkas Utama |
|---|---|---|---|---|
| #1 | **P0** | Bypass MFA via prefix `/mfa/` (`/mfa/reset/<id>/`) & overwrite secret saat re-enrollment; invalidasi sesi global | **SELESAI & TERUJI** | `apps/accounts/models.py`, `apps/accounts/migrations/0004_*.py`, `apps/core/middleware.py`, `apps/accounts/mfa.py`, `apps/accounts/views.py` |
| #2 | **P0** | Production purge gate terikat pada status simulasi MMYS & flag stale `batch.is_simulation_run` | **SELESAI & TERUJI** | `apps/retention/purge_services.py` (`get_authoritative_environment()` fail-closed) |
| #3 | **P0** | `scripts/benchmark_s7.py` memakai `.all().delete()` tanpa proteksi DB/lingkungan | **SELESAI & TERUJI** | `scripts/benchmark_s7.py` (`--authorize-benchmark`, fail-closed, `--run-id`, `--dry-run`, `--confirm-cleanup`) |
| #4 | **P0** | Backup (`backup.sh`) masih plaintext & rekonsiliasi `DeletionManifest` manual | **SELESAI & TERUJI** | `apps/retention/backup_crypto.py` (`SIJARA_BKP_V1`), `config/settings/{base,staging,production}.py`, `deploy/scripts/{backup.sh,restore.sh}`, `reconcile_deletions.py` |
| #5 | **P1** | Arsip tidak menghapus record operasional & restorasi gagal jika kasus operasional sudah dihapus | **SELESAI & TERUJI** | `apps/retention/archive_services.py` (`remove_operational_records`, `_reconstruct_case_from_bundle()`) |
| #6 | **P1** | `NAKES` dapat mengakses dashboard retensi/mutasi; `PermissionDenied` di-redirect 302 alih-alih 403 | **SELESAI & TERUJI** | `apps/retention/views.py`, `apps/retention/archive_services.py`, `templates/base.html`, `purge_expired_reports.py` |
| #7 | **P1** | Kebocoran angka mentah `coordination.active_coordination_count` & rekonstruksi sel tunggal `n < 5` melalui total | **SELESAI & TERUJI** | `apps/analytics/aggregations.py` (`summarize_teacher_suppressed_total`), `apps/analytics/selectors.py`, `templates/portal_guru/module.html` |
| #8 | **P1** | CI belum memicu tag `v*` / `workflow_dispatch`, belum ada uji DR & Browser E2E nyata di CI | **SELESAI** | `.github/workflows/ci.yml`, `scripts/browser_e2e_selenium.py` |
| #9 | **P2** | Benchmark hanya melaporkan `tracemalloc` (bukan RSS proses) & hanya latency fungsi ORM (bukan HTTP penuh) | **SELESAI & TERUJI** | `scripts/benchmark_s7.py` (`psutil` RSS + `tracemalloc`, ORM vs DB query vs full HTTP) |

## Batasan yang Tetap Dijaga
- **Aktivasi Produksi MMYS** tetap terkunci (`PENDING_CLINICAL_SIGN_OFF` / `ACTIVE_SIMULATION`).
- **`RetentionPolicy.production_purge_approved`** tetap `False` secara default.
- **Pemisahan 4 Kunci Kriptografi** pada `staging` dan `production`: `NIK_ENCRYPTION_KEY`, `ARCHIVE_ENCRYPTION_KEY`, `MFA_ENCRYPTION_KEY`, dan `BACKUP_ENCRYPTION_KEY` wajib berbeda satu sama lain.
- **Data Sintetis Eksklusif:** Tidak ada data siswa atau NIK nyata pada repositori, skrip uji, maupun dokumentasi.
