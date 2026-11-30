# Daftar Isu yang Diketahui & Utang Teknis (`KNOWN_ISSUES.md`)

**Pembaruan Terakhir:** 30 November 2026 (Stage S2.1 / `v0.3.1`)

| ID | Deskripsi | Severitas | Status / Rencana Penyelesaian |
| --- | --- | --- | --- |
| `KI-01` | **Login throttling memakai `LocMemCache`:** Counter percobaan gagal tidak terbagi antar worker Gunicorn/uWSGI pada produksi multi-proses. | **High** | Pindahkan `CACHES` ke PostgreSQL DB cache atau Redis saat tahap S6/S7 sebelum rilis produksi. |
| `KI-02` | **Pengujian PostgreSQL 16 + `pg_trgm` belum dieksekusi langsung di VM:** Migrasi kondisional `0005_pg_trgm_index` sudah tersedia, namun uji VM berjalan di SQLite. | **Medium** | Jalankan `docker compose -f deploy/docker-compose.yml up` dan eksekusi `pytest` terhadap PostgreSQL 16 pada lingkungan lokal/staging. |
| `KI-03` | **Email reset kata sandi hanya tercetak di konsol lokal:** SMTP produksi belum dikonfigurasi. | **Medium** | Konfigurasi `EMAIL_BACKEND` SMTP institusi di `config/settings/production.py` pada S7. |
| `KI-04` | **Bootstrap & HTMX dimuat via CDN pada template:** Jika server Puskesmas berjalan di jaringan intranet tanpa akses internet, aset CSS/JS tidak termuat. | **Medium** | Bundel Bootstrap 5 & HTMX ke `static/vendor/` sebelum pilot/produksi. |
| `KI-05` | **Pemrosesan import berjalan sinkron dalam batas 10 MB:** Untuk puluhan ribu baris secara bersamaan di masa depan, perlu antrean worker latar belakang. | **Low** | Arsitektur antrean job berbasis PostgreSQL + worker terpisah dijadwalkan pada Tahap S6. |
| `KI-06` | **Belum ada uji browser otomatis (Playwright) untuk viewport HP/tablet.** | **Low** | Tambahkan uji UAT manual di HP/desktop dan/atau Playwright pada S7. |

*(Catatan: Isu pemisahan kunci enkripsi NIK dari `SECRET_KEY` yang sebelumnya tercatat telah **SELESAI** diperbaiki pada `v0.3.1` dengan AES-256-GCM + `NIK_ENCRYPTION_KEY` + `NIK_HASH_PEPPER`.)*
