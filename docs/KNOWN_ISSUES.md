# Known Issues & Batasan Lingkungan — SIJARA v0.7.0

Dokumen ini mencatat seluruh keterbatasan yang diketahui secara transparan hingga penyelesaian **Stage S6 (`v0.7.0`)**.

---

## 1. Keterbatasan Lingkungan Sandbox Pengujian

1. **Verifikasi PostgreSQL 16 Langsung Belum Dijalankan di Sandbox:**
   - Layanan daemon PostgreSQL 16 tidak tersedia di lingkungan kontainer sandbox saat pengembangan S6.
   - Seluruh 65 suite uji otomatis (`pytest`) dan benchmark rollover tahunan S6 dijalankan menggunakan SQLite in-memory (`config.settings.test`, Python 3.11.2, Django 5.2.19).
   - **Tindak Lanjut Wajib:** Sebelum produksi, jalankan migrasi (`python .\manage.py migrate`) dan `python -m pytest -vv` langsung pada instance PostgreSQL 16 target (tercatat di `docs/PRODUCTION_READINESS_CHECKLIST.md`).
2. **Pengambilan Screenshot Menggunakan WeasyPrint + pdftoppm:**
   - Chromium headless mengalami *timeout* pada kontainer sandbox ini, sehingga tangkapan layar verifikasi UI S6 (`docs/screenshots_s6/*.png`) dirender dari respons HTML autentik Django test client melalui WeasyPrint + `pdftoppm`.

---

## 2. Kunci Pengaman yang Sengaja Dipertahankan Aktif

1. **Algoritma MMYS 10–18 Masih dalam Mode Simulasi (`ACTIVE_SIMULATION`):**
   - Aktivasi produksi (`ACTIVE_PRODUCTION`) tetap diblokir hingga PJ Keswa memberikan *sign-off* klinis terdokumentasi dan Administrator melakukan aktivasi produksi.
2. **Permanent Purge Produksi Terkunci (`RetentionPolicy.production_purge_approved = False`):**
   - Sesuai keputusan arsitektur P06, penghapusan permanen data produksi sengaja dinonaktifkan secara default sampai ada persetujuan formal pimpinan/tata kelola Puskesmas.
3. **Pengumpulan Sampah File `ReportRun` Berbasis Layanan / Perintah Terjadwal:**
   - Fungsi `purge_expired_report_files()` telah tersedia dan teruji otomatis (7 hari sensitif, 90 hari non-sensitif dari `created_at`), namun eksekusi periodik otomatis di server produksi (mis. melalui cron/systemd timer/Celery Beat) perlu dihubungkan pada tahap deployment produksi (S7/deployment).

---

## 3. Catatan Perbaikan dari Tahap Sebelumnya yang Telah Terselesaikan

- **Flaky CSRF pada `test_p03_s3_scoring.py`:** Sudah diperbaiki dengan mengabaikan nilai token acak `csrfmiddlewaretoken` saat memeriksa kata terlarang di HTML.
- **Proteksi `ScoringExecution.screening` (`on_delete=PROTECT`) saat Purge:** Sudah ditangani di `apps/retention/purge_services.py` dengan menghapus dependen `ScoringExecution`, `RiskIndicator`, dan `ScreeningResult` secara atomik di dalam transaksi purge sebelum menghapus `ScreeningRecord`.
- **Fingerprint Kandidat Purge tanpa `updated_at` pada `ScreeningRecord`:** Sudah ditangani dengan menyusun *fingerprint* SHA-256 berbasis `created_at`, `screening_date`, `verification_status`, dan `consent_status`.
