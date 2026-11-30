# Daftar Isu & Keterbatasan Diketahui (Known Issues) — SIJARA v0.4.0

1. **Verifikasi PostgreSQL 16 Nyata Belum Dijalankan di Sandbox:**
   - Suite uji `pytest` (51/51 lulus) dijalankan pada SQLite in-memory karena layanan PostgreSQL 16 tidak berjalan di lingkungan sandbox. Migrasi `participants.0005_pg_trgm_index` bersifat kondisional (`connection.vendor == "postgresql"`) dan perlu diverifikasi langsung pada Docker Compose PostgreSQL 16 sebelum produksi.
2. **Validasi Klinis Buku Saku Skrining 2026 (Gerbang Produksi MMYS):**
   - Algoritma `MMYS_10_18 v1.0` saat ini hanya diperbolehkan aktif pada status **`ACTIVE_SIMULATION`** untuk data sintetis. Aktivasi **`ACTIVE_PRODUCTION`** sengaja diblokir di kode hingga **PJ Keswa** melakukan peninjauan Buku Saku Skrining Kesehatan Jiwa 2026 dan mencatat sign-off klinis di `/skrining/algoritma/`.
3. **Instrumen Non-MMYS (PHQ-4, SRQ-20, EPDS):**
   - Skema `Instrument` dan `AlgorithmVersion` sudah siap menampung instrumen lain, namun aturan skoring PHQ-4, SRQ-20, dan EPDS sengaja belum diaktifkan pada Tahap S3 sesuai batasan ruang lingkup P03.
4. **Manajemen Kasus (S4) & Export BNBA Resmi (S5) Belum Diimplementasikan:**
   - Menu *Dokumentasi Tindak Lanjut* pada Portal Guru dan fitur export Excel BNBA (yang akan menggunakan `Participant.get_nik()` untuk dekripsi NIK resmi oleh staf berwenang) dijadwalkan pada Tahap S4 dan S5.
