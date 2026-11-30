# Daftar Isu & Keterbatasan Diketahui (Known Issues) — SIJARA v0.5.0

1. **Verifikasi PostgreSQL 16 Nyata Belum Dijalankan di Sandbox:**
   - Suite uji `pytest` (55/55 lulus) berjalan pada SQLite in-memory. Pengujian pada PostgreSQL 16 nyata (Docker Compose) termasuk indeks kondisional `pg_trgm` tetap perlu dijalankan pada lingkungan lokal/staging.
2. **Validasi Klinis Buku Saku Skrining 2026 (Gerbang Produksi MMYS):**
   - Aktivasi `ACTIVE_PRODUCTION` pada algoritma `MMYS_10_18` tetap diblokir hingga **PJ Keswa** melakukan sign-off klinis setelah meninjau Buku Saku Skrining 2026. Seluruh fitur manajemen kasus pada mode simulasi hanya boleh memproses data sintetis.
3. **Pelaporan BNBA Resmi (S5) & Instrumen Tambahan (PHQ-4/SRQ-20/EPDS):**
   - Export workbook BNBA 13 sheet resmi (Tahap S5) dan aktivasi aturan skoring instrumen non-MMYS belum diimplementasikan sesuai ruang lingkup P04.
4. **Notifikasi Eksternal (Email/WhatsApp/SMS):**
   - Sesuai ruang lingkup P04, notifikasi bersifat *in-app* pada `/notifikasi/` tanpa layanan eksternal berbayar.
