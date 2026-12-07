# Known Issues, Batasan Pengujian & Backlog Pasca-Rilis (`KNOWN_ISSUES.md`) — SIJARA `v1.0.0-rc.1`

## 1. Pengaman Tata Kelola yang Sengaja Tetap Aktif (Wajib Keputusan Institusi)
1. **Algoritma Klinis MMYS 10–18 Belum Diaktifkan ke `ACTIVE_PRODUCTION`:** Pada lingkungan `PRODUCTION`, skoring otomatis terblokir secara *fail-closed* hingga verifikasi Buku Saku 2026 oleh PJ Kesehatan Jiwa, `clinical_sign_off`, dan aktivasi terpisah oleh `ADMIN`.
2. **`RetentionPolicy.production_purge_approved = False`:** Penghapusan permanen data produksi tetap terkunci hingga ada penetapan hukum resmi terkait rekonsiliasi masa retensi operasional 2 tahun vs kewajiban Rekam Medis Elektronik 25 tahun (Permenkes No. 24 Tahun 2022).
3. **100% Data Sintetis:** Paket kandidat `v1.0.0-rc.1` tidak memuat data pasien/siswa asli, `.env` aktual, maupun kredensial produksi.

## 2. Keterbatasan Lingkungan Pengujian Lokal Saat Pembuatan Kandidat
1. **Docker Desktop Daemon & PostgreSQL 16 Lokal:** Daemon Docker pada mesin pengembang saat paket ini disusun dalam kondisi tidak aktif (`dockerDesktopLinuxEngine` offline), sehingga suite unit/integrasi lokal dijalankan pada Python 3.15.2 + Django 5.2.19 + SQLite, sementara 7 tes spesifik PostgreSQL 16 (`test_p07_2_concurrency_pg.py` dkk.) berstatus `SKIPPED` di lokal dan wajib diverifikasi melalui pipeline GitHub Actions PostgreSQL 16 (`.github/workflows/ci.yml` — status `PENDING CI`).
2. **Benchmark Skala Besar (10k / 50k / 100k) & Selenium Browser E2E:** Belum dijalankan langsung pada PostgreSQL 16 di lingkungan lokal ini; skrip `scripts/benchmark_s7.py` dan `scripts/browser_e2e_selenium.py` telah disiapkan untuk eksekusi CI/staging PostgreSQL 16.
3. **CSP `style-src 'unsafe-inline'`:** Masih dipertahankan sementara untuk kompatibilitas sejumlah utilitas Bootstrap/Chart.js; `script-src` tetap ketat berbasis *per-request nonce* tanpa `'unsafe-inline'`.

## 3. Backlog Pengembangan Pasca-Persetujuan Produksi (Sengaja Ditunda)
- **Integrasi Otomatis Google Forms (API/Webhook):** Ditunda dari ruang lingkup `v1.0.0-rc.1`. Rencana arsitektur mencakup penarikan OAuth2 Service Account atau webhook bertanda tangan HMAC-SHA256 anti-replay, kolom unik idempotensi `external_response_id`, antrean karantina pra-verifikasi, masking NIK, validasi consent/usia, dan kajian kepatuhan transfer data UU PDP. Fitur impor spreadsheet ekspor Google Forms tetap berfungsi penuh.
- **Integrasi WhatsApp / AI Klinis:** Tidak termasuk ruang lingkup rilis.
