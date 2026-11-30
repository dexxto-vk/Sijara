# Laporan Verifikasi Otomatis, DR Terenkripsi, Benchmark & Browser E2E — SIJARA P07.1 (`v0.8.1`)

**Tanggal Pengujian:** 30 November 2026

## 1. Hasil Analisis Statis & Pemeriksaan Django (Sandbox)

| Pemeriksaan | Perintah | Hasil |
|---|---|---|
| Lint (Ruff) | `ruff check apps config tests scripts` | **LULUS (0 error)** |
| Keamanan Statis (Bandit) | `bandit -r apps config -ll -x "*/migrations/*"` | **LULUS (0 Medium, 0 High; 12.555 baris dipindai)** |
| System Check & Drift Migrasi | `django check` & `makemigrations --check --dry-run` | **LULUS (0 issues, No changes detected)** |
| Production Deploy Check (4 Kunci Terpisah) | `django check --deploy --fail-level WARNING` (`config.settings.production`) | **LULUS (0 issues / 0 warnings)** |
| Audit Dependensi (`pip-audit`) | `pip-audit -r requirements.txt` | **TIDAK DAPAT DIVERIFIKASI DI SANDBOX** (SSL proxy kontainer menolak koneksi ke `pypi.org`; wajib diverifikasi di GitHub Actions CI dan PowerShell Windows lokal — pada `v0.8.0` di Windows lokal tercatat 0 kerentanan). |

## 2. Hasil Suite Uji Otomatis (`pytest`) — SQLite & PostgreSQL 15.20

| Mesin Database | Versi Aktual | Hasil | Durasi |
|---|---|---|---|
| SQLite (Test Default) | Python 3.11.2 / Django 5.2.19 | **77/77 LULUS** (termasuk 9 uji baru P07.1) | 5,54 detik |
| PostgreSQL Lokal Sandbox | **PostgreSQL 15.20** (Debian 15.20-0+deb12u1) | **77/77 LULUS** (identik 100%) | 6,80 detik |
| PostgreSQL 16 (Target Produksi) | `postgres:16-alpine` | **Dikonfigurasi & dijalankan otomatis di GitHub Actions CI** (`.github/workflows/ci.yml`); sandbox kontainer hanya menyediakan biner PostgreSQL 15.20 dan tidak dilabeli sebagai PostgreSQL 16. | — |

## 3. Uji Disaster Recovery (Backup Terenkripsi `SIJARA_BKP_V1` & Restorasi Terisolasi) — PostgreSQL 15.20

Diujikan langsung terhadap dua database PostgreSQL 15.20 terpisah (`sijara_dr_src` -> `sijara_dr_staging`):
1. `deploy/scripts/backup.sh`: menghasilkan `sijara_backup_*.sijara.bkp.enc` (34.434 byte, AES-256-GCM `SIJARA_BKP_V1`, key `bk1`) + `*.manifest.json` non-sensitif (`encryption_keys_excluded: true`), serta menghapus direktori sementara plaintext secara otomatis.
2. **Uji Blokir Produksi:** `SIJARA_ENVIRONMENT=PRODUCTION sh deploy/scripts/restore.sh ...` **DIBLOKIR (exit code 2)**.
3. **Uji Integritas / Tamper:** Modifikasi 1 byte pada berkas `.sijara.bkp.enc` **DIBLOKIR (exit code 1)** oleh verifikasi SHA-256 / AES-GCM.
4. **Uji Restorasi Staging + Rekonsiliasi Otomatis:** `SIJARA_ENVIRONMENT=STAGING sh deploy/scripts/restore.sh ...` **LULUS** — database & `PRIVATE_STORAGE_ROOT` pulih konsisten, `reconcile_deletions --apply` otomatis menghapus 1 catatan skrining yang tercatat di `DeletionManifest` sehingga tidak muncul kembali, dan `django check` lulus 0 isu.

## 4. Hasil Benchmark Aman Terisolasi (`scripts/benchmark_s7.py`) — PostgreSQL 15.20 (`sijara_bench_isolated`)

- **Dry-run (`--authorize-benchmark --dry-run`):** Lulus tanpa mutasi database.
- **Cleanup selektif (`--confirm-cleanup`):** Menghapus 100% hanya record ber-tag `run-id` (`B34F61` & `B34F62`).

| Skala (Peserta / Skrining) | Seed (dtk) | Throughput (baris/dtk) | `tracemalloc` Peak (MB) | `psutil` Process RSS (MB) | Search ORM p50 (ms) | Analytics Fn p50 (ms / DB ms) | Full HTTP `/analitik/dashboard/` p50 (ms / DB ms / queries) |
|---|---|---|---|---|---|---|---|
| **1.000 / 2.000** | 1,561 | 1.281,2 | 29,66 | 68,61 -> 135,62 | 2,00 | 23,77 (DB 2,0; 8q) | 188,45 (DB 14,0; 49q) |
| **10.000 / 20.000** | 16,464 | 1.214,8 | 8,75 | 139,44 -> 139,47 | 6,39 | 39,57 (DB 18,0; 8q) | 706,43 (DB 106,0; 49q) |

## 5. Status Uji Browser E2E Nyata (`scripts/browser_e2e_selenium.py`)

- Skrip otomatisasi browser nyata berbasis **Chromium + ChromeDriver + Selenium** (`scripts/browser_e2e_selenium.py`) telah ditulis dan diintegrasikan ke pipeline **GitHub Actions CI** (`.github/workflows/ci.yml`), mencakup viewport Desktop (`1280×800`) & Mobile (`390×844`), login/logout formulir nyata, verifikasi DOM RBAC `NAKES` (403 di dashboard retensi, read-only di arsip), verifikasi supresi `<5 (disamarkan demi privasi)` pada Portal Guru, dan cek horizontal overflow.
- **Keterbatasan Sandbox (Transparan):** Di dalam kontainer sandbox ini, Chromium 156 berhasil diluncurkan oleh Selenium, namun kebijakan organisasi kontainer (`/etc/chromium/policies/managed/`) secara eksplisit memblokir navigasi ke `localhost` dan `127.0.0.1` (`This page is blocked`). Oleh karena itu, eksekusi Browser E2E penuh + tangkapan layar PNG dijalankan di **GitHub Actions CI** (`ubuntu-latest`) dan pada mesin Windows lokal pemilik proyek (bukan digantikan oleh WeasyPrint).
