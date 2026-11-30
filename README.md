# SIJARA — Sistem Informasi Kesehatan Jiwa (Puskesmas Kecamatan Cilandak)

Aplikasi web modular monolith berbasis **Django 5.2 LTS + PostgreSQL + Bootstrap 5 + HTMX** untuk pendataan sasaran, skrining kesehatan jiwa (MMYS 10–18 tahun, serta modular untuk PHQ-4, SRQ-20, EPDS), manajemen kasus, dan pelaporan BNBA.

> **Status:** Tahap **S1 & S2** aktif dengan **database mulai bersih (tanpa data fiktif bawaan)**. Buat akun Administrator awal melalui `createsuperuser`.

## Menjalankan Secara Lokal

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Buka `http://127.0.0.1:8000/masuk/` lalu login menggunakan akun Administrator yang baru dibuat.

## Menjalankan dengan Docker Compose (PostgreSQL 16)

```bash
docker compose -f deploy/docker-compose.yml up --build
```

Untuk membuat akun Administrator awal pada kontainer Docker:

```bash
docker compose -f deploy/docker-compose.yml exec web python manage.py createsuperuser
```

## Menjalankan Pengujian Otomatis

```bash
pytest
```
