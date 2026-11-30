# SIJARA — Sistem Informasi Kesehatan Jiwa (Puskesmas Kecamatan Cilandak)

Aplikasi web modular monolith berbasis **Django 5.2 LTS + PostgreSQL + Bootstrap 5 + HTMX + Chart.js lokal** untuk pendataan sasaran, skrining kesehatan jiwa (prioritas **MMYS 10–18 tahun**, modular lintas instrumen untuk PHQ-4, SRQ-20, dan EPDS), manajemen kasus & dokumentasi privat, serta analitik & pelaporan terpadu.

> **Status Pengembangan:** Versi **0.6.0** — Tahap **S1 (Foundation & Auth)**, **S2 & S2.1 (Database, Data Processing & Security Hardening)**, **S3 (Clinical Scoring Engine MMYS)**, **S4 (Case Tracking & Documentation)**, dan **S5 (Analytics, Dashboard & Reporting Engine)** telah selesai dan terverifikasi otomatis (**60/60 `pytest` lulus**). Sistem **belum aktif untuk data pasien nyata** sebelum sign-off klinis PJ Keswa, uji PostgreSQL 16 nyata, dan penyelesaian tahap S6–S7.

## Stack Teknologi
- **Backend:** Python 3.11+, Django 5.2 LTS, Argon2 password hashing, `cryptography` (AES-256-GCM NIK)
- **Database:** PostgreSQL 16 (utama/Docker + `pg_trgm`), SQLite (pengembangan lokal & uji cepat)
- **Frontend:** Django Templates, Bootstrap 5, HTMX, **Chart.js 4.4.7 lokal** (`static/vendor/chartjs/chart.umd.min.js`), CSS kustom (`static/css/sijara.css`)
- **Pemrosesan Data & Berkas:** `openpyxl`, Python `csv`, `Pillow`, `ReportLab`, `pypdf`
- **Pengujian:** `pytest`, `pytest-django`

## Instalasi & Menjalankan Secara Lokal

```bash
pip install -r requirements.txt
python manage.py migrate
python manage.py check
python -m pytest -vv
python manage.py runserver
```

Buka `http://127.0.0.1:8000/masuk/`.
