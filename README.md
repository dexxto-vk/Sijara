# SIJARA — Sistem Informasi Kesehatan Jiwa (Puskesmas Kecamatan Cilandak)

Aplikasi web modular monolith berbasis **Django 5.2 LTS + PostgreSQL + Bootstrap 5 + HTMX + Chart.js lokal** untuk pendataan sasaran, skrining kesehatan jiwa (prioritas **MMYS 10–18 tahun**, modular lintas instrumen), manajemen kasus & dokumentasi privat, analitik & pelaporan terpadu, serta retensi data & pengarsipan terenkripsi.

> **Status Pengembangan:** Versi **0.7.0** — Tahap **S1–S6** selesai dan terverifikasi otomatis (**65/65 `pytest` lulus**). Penghapusan produksi (`RetentionPolicy.production_purge_approved`) tetap **terkunci (`False`)** dan mode simulasi aktif hingga sign-off klinis PJ Keswa, uji PostgreSQL 16 nyata, dan penyelesaian tahap akhir P07.

## Variabel Lingkungan Kunci (`.env`)
- `NIK_ENCRYPTION_KEY`, `NIK_ENCRYPTION_KEY_ID`, `NIK_HASH_PEPPER`: Enkripsi & pencarian hash NIK (AES-256-GCM).
- `ARCHIVE_ENCRYPTION_KEY`, `ARCHIVE_ENCRYPTION_KEY_ID`, `ARCHIVE_ENCRYPTION_KEY_PREVIOUS`: Enkripsi arsip kasus (AES-256-GCM) — **wajib terpisah dari `NIK_ENCRYPTION_KEY`**.

## Instalasi & Uji Lokal

```bash
pip install -r requirements.txt
python manage.py migrate
python manage.py check
python -m pytest -vv
python manage.py runserver
```
