# Daftar Isu & Keterbatasan Diketahui (Known Issues) — SIJARA v0.6.0

1. **Verifikasi PostgreSQL 16 Nyata Belum Dijalankan di Sandbox:**
   - Suite uji `pytest` (60/60 lulus) dan benchmark performa dijalankan pada SQLite in-memory. Pengujian pada PostgreSQL 16 nyata (Docker Compose) tetap perlu dilakukan di mesin lokal/staging.
2. **Mode Simulasi Aktif Hingga Sign-Off Klinis PJ Keswa:**
   - Seluruh halaman analitik dan laporan `CSV`/`XLSX`/`PDF` menampilkan label `"DATA SIMULASI — BUKAN DATA OPERASIONAL."` selama algoritma MMYS berstatus `ACTIVE_SIMULATION`. Aktivasi produksi tetap diblokir hingga tinjauan Buku Saku Skrining 2026 dan sign-off klinis PJ Keswa.
3. **Kebijakan Retensi, Pengarsipan & Penghapusan Tahunan (P06):**
   - Sesuai batasan P05, kebijakan retensi data tahunan, arsip dingin, dan penghapusan terjadwal belum diimplementasikan di tahap ini dan dijadwalkan pada **Tahap S6 (P06)**.
4. **Template Export BNBA 13 Sheet Spesifik:**
   - Report Builder S5 sudah menyediakan fondasi lintas instrumen dan export `CSV`/`XLSX`/`PDF` terkontrol; pemetaan workbook BNBA 13 sheet resmi dapat ditambahkan pada modul `apps/reports` bila diminta pada tahap lanjutan.
