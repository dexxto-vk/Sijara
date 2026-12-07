# Laporan Verifikasi Uji, Konkurensi PostgreSQL, DR T0→T1→T2 & Benchmark — SIJARA P07.2 (`v0.8.2`)

**Tanggal:** 1 Desember 2026

## 1. Analisis Statis & Pemeriksaan Django (Sandbox)
- **Ruff (`apps config tests scripts`):** LULUS (`0` error).
- **Bandit (`-ll -x "*/migrations/*"`):** LULUS (`0` Medium, `0` High pada 13.032 baris kode).
- **`django check` & `makemigrations --check --dry-run`:** LULUS (`0` issues, `No changes detected`).
- **`django check --deploy --fail-level WARNING` (5 kunci kriptografi terpisah):** LULUS (`0` issues / `0` warnings).
- **`pip-audit`:** NOT VERIFIED di sandbox (SSL proxy kontainer menolak `pypi.org`); dijalankan otomatis di GitHub Actions CI dan PowerShell lokal Windows.

## 2. Suite Uji Otomatis & Konkurensi PostgreSQL
- **SQLite (Sandbox):** **82 passed, 4 skipped** dalam 6,25 detik (4 uji konkurensi PostgreSQL sengaja dilewati di SQLite).
- **PostgreSQL 15.20 (Sandbox):** **86/86 passed** dalam 7,58 detik, mencakup seluruh 4 uji konkurensi multi-thread (`TransactionTestCase` dengan koneksi terpisah):
  - `test_concurrent_same_totp_only_one_succeeds`: **LULUS** (1 diterima, 1 ditolak).
  - `test_concurrent_same_recovery_code_only_one_succeeds`: **LULUS** (1 diterima, 1 ditolak).
  - `test_concurrent_different_recovery_codes_both_succeed`: **LULUS** (keduanya diterima).
  - `test_concurrent_purge_same_batch_only_one_succeeds`: **LULUS** (hanya 1 eksekusi purge berhasil, 1 ditolak).
- **PostgreSQL 16 (Target Otoritatif):** Dikonfigurasi di `.github/workflows/ci.yml` (`postgres:16-alpine`) — status **MENUNGGU RUN CI** setelah push `v0.8.2`.

## 3. Bukti Uji DR Dua-Database (`T0 → T1 → T2`) — PostgreSQL 15.20
- **T0 (`sijara_dr_a`):** 2 skrining sintetis (`SCR-DR72-PURGE-T1` tahun 2023 & `SCR-DR72-KEEP-2026` tahun 2026) dibackup terenkripsi `SIJARA_BKP_V1` (AES-256-GCM, 34.668 byte).
- **T1 (`sijara_dr_a`):** `SCR-DR72-PURGE-T1` dihapus permanen melalui alur retensi terotorisasi (`DEL-00001`), menghasilkan 1 entri pada external deletion ledger JSONL (`seq=1`, HMAC-SHA256) + checkpoint independen.
- **T2 (`sijara_dr_b` terpisah):** Snapshot T0 direstorasi ke DB B melalui `deploy/scripts/restore.sh --confirm-destructive-restore --expected-db-name sijara_dr_b --expected-db-host 127.0.0.1 --ledger-path ... --checkpoint-path ...`.
- **Hasil:** `[RECONCILE APPLIED] Memeriksa 1 entri ledger & menghapus reintroduksi: 1 skrining, 0 hasil, 0 indikator risiko.` — `SCR-DR72-PURGE-T1` tidak muncul kembali di DB B, sedangkan `SCR-DR72-KEEP-2026` tetap utuh.

## 4. Hasil Benchmark Allowlist Terisolasi (`sijara_bench_isolated`, PG 15.20)
| Skala (Peserta / Skrining) | `tracemalloc` Peak (MB) | `psutil` RSS (MB) | Analytics Fn p50 (ms / DB ms) | Full HTTP `/analitik/dashboard/` p50 (ms / DB ms / q) | Export CSV 1k (ms / bytes) | Export XLSX 1k (ms / bytes) |
|---|---|---|---|---|---|---|
| **1.000 / 2.000** | 16,44 | 112,53 → 128,30 | 25,26 (2,0; 8q) | 186,25 (15,0; 49q) | 4,65 ms / 66.053 B | 153,74 ms / 26.252 B |
| **10.000 / 20.000** | 8,75 | 132,12 → 135,68 | 38,72 (16,0; 8q) | 688,95 (101,0; 49q) | 5,03 ms / 66.053 B | 168,76 ms / 26.503 B |
| **50.000 / 100.000** | *Tidak dijalankan di sandbox (batas durasi eksekusi)* | — | — | — | — | — |

## 5. Browser E2E (`1366×768`, `768×1024`, `390×844` + 10 Screenshot)
- Skrip `scripts/browser_e2e_selenium.py` menggunakan CDP `Emulation.setDeviceMetricsOverride` dengan asersi JS `window.innerWidth == expected_w` & `window.innerHeight == expected_h` dan terintegrasi pada GitHub Actions CI (`actions/upload-artifact@v4`, `retention-days: 14`).
- Di sandbox, kebijakan Chromium kontainer memblokir `127.0.0.1` (`NOT VERIFIED` di sandbox; diverifikasi otomatis pada GitHub Actions CI setelah push `v0.8.2`).
