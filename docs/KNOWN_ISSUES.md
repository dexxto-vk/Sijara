# Daftar Isu yang Diketahui & Utang Teknis (`KNOWN_ISSUES.md`)

**Pembaruan Terakhir:** 30 November 2026 (Stage S1 / v0.2.0)

| ID | Deskripsi | Severitas | Status / Rencana Penyelesaian |
| --- | --- | --- | --- |
| `KI-01` | **Login throttling memakai `LocMemCache`:** Counter percobaan gagal tidak terbagi antar worker Gunicorn/uWSGI pada produksi multi-proses. | **High** | Pindahkan `CACHES` ke PostgreSQL DB cache atau Redis saat tahap S6/S7 sebelum rilis produksi. |
| `KI-02` | **Kunci enkripsi NIK masih diturunkan dari `SECRET_KEY`:** Rotasi `SECRET_KEY` akan memengaruhi dekripsi NIK dan `nik_hash`. | **High** | Pisahkan variabel lingkungan `NIK_ENCRYPTION_KEY` dan `NIK_HASH_PEPPER` sebelum menyimpan data nyata (S6). |
| `KI-03` | **Pengujian PostgreSQL 16 + `pg_trgm` belum dieksekusi langsung:** Uji otomatis baru berjalan di SQLite in-memory karena daemon PostgreSQL tidak aktif di VM. | **Medium** | Jalankan `docker compose -f deploy/docker-compose.yml up` dan eksekusi `pytest` terhadap PostgreSQL 16 pada komputer lokal/staging. |
| `KI-04` | **Email reset kata sandi hanya tercetak di konsol lokal:** SMTP produksi belum dikonfigurasi. | **Medium** | Konfigurasi `EMAIL_BACKEND` SMTP institusi di `config/settings/production.py` pada S7. |
| `KI-05` | **Bootstrap & HTMX dimuat via CDN pada template:** Jika server Puskesmas berjalan di jaringan intranet tanpa akses internet, aset CSS/JS tidak termuat. | **Medium** | Unduh dan bundel Bootstrap 5 & HTMX secara lokal ke `static/vendor/` sebelum pilot/produksi. |
| `KI-06` | **Belum ada uji browser otomatis (Playwright) untuk viewport HP/tablet:** Responsivitas diverifikasi lewat struktur kelas Bootstrap, belum via tangkapan layar E2E. | **Low** | Tambahkan uji UAT manual di HP/desktop dan/atau Playwright pada S7. |
| `KI-07` | **Modul `lifecycle` dan `audit` berdampingan:** Model `AuditEvent` tinggal di `apps/lifecycle` dan diekspor ulang sebagai `AuditLog` di `apps/audit`. | **Low** | Pertahankan alias ini agar migrasi tetap stabil, atau konsolidasikan secara terkontrol pada tahap S6. |
