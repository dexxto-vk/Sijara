# Laporan Pengujian, PostgreSQL, Benchmark & Responsivitas — SIJARA v0.8.0

**Tanggal Pengujian:** 30 November 2026  
**Lingkungan Sandbox:** Python 3.11.2 · Django 5.2.19 · pytest 9.2.0 · SQLite in-memory & PostgreSQL **15.20** (Debian 12 bookworm)  
**Target Produksi & CI/CD:** PostgreSQL **16** (`postgres:16-alpine` di `deploy/docker-compose.yml` & `.github/workflows/ci.yml`)

---

## 1. Hasil Uji Regresi Otomatis & End-to-End (S1–S7)

Seluruh **68 tes otomatis** (termasuk 9 alur E2E terintegrasi A–I, suite MFA TOTP, suite keamanan OWASP/CSP/`/healthz/`, serta seluruh regresi S1–S6) dijalankan pada **dua mesin basis data nyata**:

| Mesin Basis Data | Jumlah Tes | Hasil | Catatan |
|---|---|---|---|
| **SQLite in-memory** (`config.settings.test`) | 68 | **68/68 LULUS** | Regresi cepat lokal S1–S7 |
| **PostgreSQL 15.20** (`127.0.0.1:5433/sijara_test`) | 68 | **68/68 LULUS** | Termasuk migrasi `pg_trgm`, `accounts.0003` MFA, transaksi, constraint & isolasi |
| **PostgreSQL 16** (GitHub Actions CI) | 68 | **Terkonfigurasi di `.github/workflows/ci.yml`** | Kontainer sandbox Debian 12 menyediakan paket sistem PostgreSQL 15.20; verifikasi PostgreSQL 16 berjalan otomatis via `postgres:16-alpine` di CI/Docker Compose |

### Cakupan Alur End-to-End (Workflow A–I)
- **A (Registrasi & Persetujuan Admin):** Pendaftaran Nakes/PJ Keswa/Guru → blokir pendaftaran Admin → persetujuan Admin → login & dashboard peran.
- **B (Manajemen Sekolah & Target):** Pembuatan sekolah, alias, penugasan Guru, target agregat & individual.
- **C & D (Impor Massal & Skrining Manual):** Impor CSV/XLSX multi-sheet, validasi magic-byte, rollback efek DB, input skrining manual, dan skoring MMYS 10–18 otomatis.
- **E (Kasus Tindak Lanjut & Dokumentasi):** Buka kasus dari hasil skrining, penugasan staf, catatan klinis, lampiran privat, salinan sekolah tersanitasi, rujukan, dan penutupan/pembukaan kembali.
- **F (Portal Guru):** Isolasi sekolah ketat, proteksi `n < 5` + *complementary suppression*, Q7–Q11 dan NIK tidak pernah terekspos, blokir HTTP 403 ke `/retensi/`.
- **G (Analitik & ReportRun):** 3 mode denominator cakupan, Custom Report Builder, penyimpanan `ReportRun` *immutable* di penyimpanan privat.
- **H & I (Retensi, Arsip Terenkripsi & Restorasi):** Evaluasi retensi 2 tahun kalender, arsip kasus *unresolved* AES-256-GCM, ekspor SHA-256, `Purge Preview`, verifikasi kunci `production_purge_approved=False`, dan restorasi arsip dengan pelestarian `case_code` asli.

---

## 2. Hasil Benchmark Sintetis Deterministik (`scripts/benchmark_s7.py`)

Dijalankan langsung terhadap **PostgreSQL 15.20** menggunakan `scripts/benchmark_s7.py --scales 1000 10000 50000 --encounters-per-participant 2` (data sintetis 100%, hingga **50.000 peserta dan 100.000 skrining**):

| Skala Data | Waktu Seed (dtk) | Throughput Insert (baris/dtk) | Memori Puncak (MB) | Pencarian Peserta p50 / p95 (Query) | Analitik Dashboard p50 / p95 (Query) | Ekspor 1.000 Baris p50 / p95 (Query) |
|---|---|---|---|---|---|---|
| **1.000 peserta / 2.000 skrining** | 1,437 | 1.391,8 | 6,46 | 1,65 ms / 3,34 ms (`1` query) | 22,73 ms / 27,54 ms (`8` query) | 123,95 ms / 175,65 ms (`1` query) |
| **10.000 peserta / 20.000 skrining** | 16,269 | 1.229,3 | 8,77 | 4,88 ms / 7,51 ms (`1` query) | 36,34 ms / 41,14 ms (`8` query) | 156,33 ms / 157,96 ms (`1` query) |
| **50.000 peserta / 100.000 skrining** | 90,984 | 1.099,1 | 53,70 | 20,06 ms / 31,69 ms (`1` query) | 105,86 ms / 133,49 ms (`8` query) | 146,08 ms / 153,56 ms (`1` query) |

**Analisis Skalabilitas:**
- Jumlah query tetap konstan (`1` query untuk pencarian & ekspor `select_related`, `8` query agregasi ORM untuk dashboard) dari 2.000 hingga 100.000 skrining — menandakan bebas masalah *N+1 query*.
- Pada 100.000 skrining, p95 dashboard tetap di **133,49 ms** dan konsumsi memori puncak hanya **53,70 MB**, jauh di bawah batas VPS entry-level 512 MB–1 GB RAM.

---

## 3. QA Antarmuka, Responsivitas & Tangkapan Layar (`docs/screenshots_s7/`)

Pengujian tampilan dilakukan pada 3 viewport (**Desktop `1280×800`**, **Tablet `768×1024`**, **Mobile `390×844`**) menggunakan aset CSS/JS 100% lokal (Bootstrap 5.3.3, HTMX 2.0.4, Chart.js 4.4.7). Karena Chromium headless mengalami *timeout* pada kontainer sandbox ini, tangkapan layar dirender dari respons HTML autentik Django test client melalui WeasyPrint + `pdftoppm`:

- `docs/screenshots_s7/01_login_desktop.png` & `02_login_mobile.png`
- `docs/screenshots_s7/03_dashboard_desktop.png`, `04_dashboard_tablet.png`, `05_dashboard_mobile.png`
- `docs/screenshots_s7/06_mfa_enroll_desktop.png`
