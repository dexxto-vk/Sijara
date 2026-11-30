# SIJARA — Sistem Informasi Kesehatan Jiwa (Puskesmas Kecamatan Cilandak)

Aplikasi web modular monolith berbasis **Django 5.2 LTS + PostgreSQL + Bootstrap 5 + HTMX** untuk pendataan sasaran, skrining kesehatan jiwa (prioritas **MMYS 10–18 tahun**, modular untuk PHQ-4, SRQ-20, dan EPDS), manajemen kasus & dokumentasi tindak lanjut privat, serta pelaporan BNBA.

> **Status Pengembangan:** Versi **0.5.0** — Tahap **S1 (Foundation & Auth)**, **S2 & S2.1 (Database, Data Processing & Security Hardening)**, **S3 (Clinical Scoring Engine MMYS)**, dan **S4 (Case Tracking & Documentation Management)** telah selesai dan terverifikasi secara otomatis (**55/55 `pytest` lulus**). Sistem **belum aktif untuk data pasien nyata** sebelum sign-off klinis PJ Keswa, uji PostgreSQL 16 nyata, dan penyelesaian tahap S5–S7.

## Stack Teknologi
- **Backend:** Python 3.11+, Django 5.2 LTS, Argon2 password hashing, `cryptography` (AES-256-GCM NIK)
- **Database:** PostgreSQL 16 (utama/Docker + `pg_trgm`), SQLite (pengembangan lokal & uji cepat)
- **Frontend:** Django Templates, Bootstrap 5, HTMX, CSS kustom (`static/css/sijara.css`)
- **Pemrosesan Data & Berkas:** `openpyxl`, Python `csv`, `Pillow`, `ReportLab`, `pypdf`
- **Pengujian:** `pytest`, `pytest-django`

## Instalasi & Menjalankan Secara Lokal (Mulai Bersih — SQLite)

```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# Instal dependensi
pip install -r requirements.txt
cp .env.example .env
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Buka `http://127.0.0.1:8000/masuk/`.

## Menjalankan dengan Docker Compose (PostgreSQL 16)

```bash
docker compose -f deploy/docker-compose.yml up --build
docker compose -f deploy/docker-compose.yml exec web python manage.py createsuperuser
```

## Pengujian Otomatis

```bash
python -m pytest -vv
```

Suite pengujian mencakup S1 (`test_s1_foundation.py`, `test_p01_s1_acceptance.py`), S2 & S2.1 (`test_s2_data_processing.py`, `test_p02_s2_acceptance.py`, `test_p02_1_hardening.py`), S3 (`test_p03_s3_scoring.py`), dan S4 (`test_p04_s4_cases.py` — pembukaan kasus, alur status/penutupan/reopen, lampiran privat Pillow+`pypdf`, salinan sekolah tersanitasi terpisah, rujukan, pencarian, export CSV/XLSX terkontrol, notifikasi internal, dan RBAC).
