# SIJARA — Sistem Informasi Kesehatan Jiwa (Puskesmas Kecamatan Cilandak)

Aplikasi web modular monolith berbasis **Django 5.2 LTS + PostgreSQL + Bootstrap 5 + HTMX** untuk pendataan sasaran, skrining kesehatan jiwa (prioritas MMYS 10–18 tahun, modular untuk PHQ-4, SRQ-20, dan EPDS), manajemen kasus, dan pelaporan BNBA.

> **Status Pengembangan:** Tahap **S1 (Foundation & Authentication)** selesai dan terverifikasi secara lokal (disertai fondasi awal S2 pada `participants` dan `imports`). Sistem **belum siap produksi** sebelum tahap S2–S7, uji PostgreSQL nyata, uji keamanan, dan validasi klinis disahkan.

## Stack Teknologi
- **Backend:** Python 3.11+, Django 5.2 LTS, Argon2 password hashing
- **Database:** PostgreSQL 16 (utama/Docker), SQLite (pengembangan lokal & uji cepat)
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

## Data Sintetis Opsional (Khusus Pengujian Lokal `DEBUG=True`)
Aplikasi **tidak** mengisi data fiktif secara otomatis. Apabila ingin menguji tampilan dengan 5 sekolah dan 32 peserta fiktif di lingkungan lokal:

```bash
python manage.py seed_s1_demo
```

Perintah ini otomatis diblokir apabila `DEBUG=False`. Jangan pernah memasukkan data pasien nyata ke dalam repositori atau lingkungan prototipe.

## Menjalankan Pengujian Otomatis

```bash
python manage.py check
pytest -vv
```

## Pemecahan Masalah Singkat
- **Error `ExecutionPolicy` di Windows PowerShell saat aktivasi `.venv`:** jalankan `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.
- **Login diblokir HTTP 429 saat pengujian:** tunggu 10 menit atau restart server lokal untuk mereset `LocMemCache`.
- **Email reset kata sandi tidak masuk inbox:** pada mode lokal (`config.settings.local`), tautan reset dicetak langsung di jendela terminal (`console.EmailBackend`).

## Batasan yang Diketahui
Lihat rincian lengkap pada `docs/KNOWN_ISSUES.md` dan `docs/DEVELOPMENT_REPORT_S1.md`.
