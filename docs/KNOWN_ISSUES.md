# Known Issues & Batasan Lingkungan — SIJARA v0.8.0

Catatan transparan seluruh keterbatasan lingkungan pengujian dan pengaman yang sengaja dipertahankan aktif hingga rilis **P07 / Stage S7 (`v0.8.0`)**.

---

## 1. Batasan Lingkungan Sandbox Pengujian

1. **Versi PostgreSQL Sandbox (`15.20`) vs Target Produksi (`16`):**
   - Repositori OS kontainer sandbox (Debian 12 bookworm) menyediakan `postgresql-15` (`15.20`). Seluruh 68/68 tes otomatis, uji backup/restore nyata, dan benchmark 1k–100k telah dijalankan langsung di atas **PostgreSQL 15.20**.
   - Verifikasi langsung pada **PostgreSQL 16** telah disiapkan otomatis melalui `postgres:16-alpine` di `deploy/docker-compose.yml` dan `.github/workflows/ci.yml`.
2. **`pip-audit` di Kontainer Sandbox:**
   - Eksekusi `pip-audit --local` di sandbox gagal terhubung ke `pypi.org` karena sertifikat SSL proxy self-signed pada kontainer (`CERTIFICATE_VERIFY_FAILED`).
   - Pemeriksaan `pip-audit -r requirements.txt` sudah dipasang sebagai gerbang wajib pada `.github/workflows/ci.yml` dan dapat dijalankan langsung pada mesin lokal Windows/Linux.
3. **Render Screenshot Responsif:**
   - Chromium headless mengalami *timeout* di kontainer uVM sandbox, sehingga 6 tangkapan layar responsif S7 (`docs/screenshots_s7/*.png`) dirender dari HTML autentik Django test client melalui WeasyPrint + `pdftoppm`.

---

## 2. Pengaman Tata Kelola yang Sengaja Tetap Aktif

1. **MMYS 10–18 Tetap pada Mode Simulasi (`ACTIVE_SIMULATION`):** Aktivasi produksi diblokir hingga *sign-off* klinis PJ Keswa dan aktivasi terpisah Administrator.
2. **`RetentionPolicy.production_purge_approved = False`:** Penghapusan permanen data produksi tetap terkunci sampai ada persetujuan formal pimpinan Puskesmas.
3. **Data Sintetis 100%:** Aplikasi dan paket rilis `v0.8.0` tidak berisi data pasien nyata dan basis data produksi harus dimulai dari kondisi kosong.
