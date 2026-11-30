# SIJARA — Sistem Informasi Kesehatan Jiwa (Puskesmas Kecamatan Cilandak)

Aplikasi web modular monolith berbasis **Django 5.2 LTS + PostgreSQL + Bootstrap 5 + HTMX** untuk pendataan sasaran, skrining kesehatan jiwa (prioritas **MMYS 10–18 tahun**, modular untuk PHQ-4, SRQ-20, dan EPDS), manajemen kasus, dan pelaporan BNBA.

> **Status Pengembangan:** Versi **0.4.0** — Tahap **S1 (Foundation & Auth)**, **S2 & S2.1 (Database, Data Processing & Security Hardening)**, dan **S3 (Clinical Scoring Engine — MMYS 10–18 tahun)** telah selesai dan terverifikasi secara otomatis (**51/51 `pytest` lulus**). Sistem **belum aktif untuk data pasien nyata** sebelum sign-off klinis PJ Keswa, uji PostgreSQL 16 nyata, dan penyelesaian tahap S4–S7.

## Stack Teknologi
- **Backend:** Python 3.11+, Django 5.2 LTS, Argon2 password hashing, `cryptography` (AES-256-GCM NIK)
- **Database:** PostgreSQL 16 (utama/Docker + `pg_trgm`), SQLite (pengembangan lokal & uji cepat)
- **Frontend:** Django Templates, Bootstrap 5, HTMX, CSS kustom (`static/css/sijara.css`)
- **Pemrosesan Data & Berkas:** `openpyxl`, Python `csv`, `Pillow`, `ReportLab`
- **Pengujian:** `pytest`, `pytest-django`

## Prasyarat
- Python 3.11+ dan `pip`
- Git (untuk manajemen repositori lokal)
- Docker & Docker Compose (opsional, direkomendasikan untuk menjalankan PostgreSQL 16)

## Instalasi & Menjalankan Secara Lokal (Mulai Bersih — SQLite)

```bash
# 1. Buat virtual environment
python -m venv .venv

# 2. Aktifkan virtual environment
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# Linux / macOS:
source .venv/bin/activate

# 3. Instal dependensi
pip install -r requirements.txt

# 4. Salin variabel lingkungan (sesuaikan nilai lokal)
cp .env.example .env

# 5. Jalankan migrasi database
python manage.py migrate

# 6. Buat akun Administrator pertama (database mulai bersih tanpa data fiktif)
python manage.py createsuperuser

# 7. Jalankan server pengembangan
python manage.py runserver
```

Buka `http://127.0.0.1:8000/masuk/`.

## Menjalankan dengan Docker Compose (PostgreSQL 16)

```bash
docker compose -f deploy/docker-compose.yml up --build
```

Untuk membuat akun Administrator awal pada kontainer Docker:

```bash
docker compose -f deploy/docker-compose.yml exec web python manage.py createsuperuser
```

## Pengujian Otomatis

```bash
python -m pytest -vv
```

Suite pengujian mencakup S1 (`test_s1_foundation.py`, `test_p01_s1_acceptance.py`), S2 & S2.1 (`test_s2_data_processing.py`, `test_p02_s2_acceptance.py`, `test_p02_1_hardening.py`), dan S3 (`test_p03_s3_scoring.py` — 8 pola ansietas, 8 pola depresi, indikator risiko Q7–Q11 independen, lifecycle 5 tahap + immutability algoritma, isolasi ketat Portal Guru, dan anti double-counting dashboard).
