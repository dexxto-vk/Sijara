# Panduan Deployment Produksi SIJARA (`v1.0.0-rc.1`)

**Instansi:** Puskesmas Kecamatan Cilandak  
**Stack:** Django 5.2 LTS · PostgreSQL 16 · Gunicorn · DB-Backed Import Worker · WhiteNoise (Static Only) · Docker Compose

---

## 1. Prasyarat Infrastruktur

- Host Linux (Ubuntu 24.04 LTS / Debian 12+) berada di wilayah hukum Indonesia sesuai Permenkes No. 24 Tahun 2022 Pasal 29.
- Docker Engine 24+ & Docker Compose v2, atau PostgreSQL 16 terkelola + Python 3.11+.
- Reverse proxy HTTPS (Nginx / Caddy / Traefik) dengan TLS 1.2/1.3 aktif meneruskan header `X-Forwarded-Proto: https` dan `X-Forwarded-For`.
- Empat volume persisten terpisah (tidak pernah dipublikasikan melalui web server / WhiteNoise):
  1. `sijara_pgdata` — data PostgreSQL 16.
  2. `sijara_private_storage` (`/data/private_storage`) — dokumen kasus terenkripsi `SIJARA_DOC_V1` & file `ReportRun`.
  3. `sijara_archives` (`/data/archives`) — arsip kasus *unresolved* terenkripsi `SIJARA_ARC_V1`.
  4. `sijara_external_governance` (`/data/external_governance`) — `deletion_ledger.jsonl`, checkpoint independen, `worker_heartbeat.json`, dan `maintenance_last_run.json` (harus direplikasi terpisah dari snapshot DB & `private_storage`).

## 2. Instalasi dari Awal

1. Salin `.env.example` menjadi `.env` dengan izin ketat (`chmod 600 .env`) dan isi 4 kunci independen produksi (lihat `docs/ENVIRONMENT_CONFIGURATION.md`).
2. Pastikan `DJANGO_SETTINGS_MODULE=config.settings.production`, `SIJARA_ENVIRONMENT=PRODUCTION`, `ENABLE_DJANGO_ADMIN=false`, `SIJARA_ALLOW_DERIVED_OPS_KEYS=false`.
3. Bangun image & jalankan kontainer:
   ```bash
   cd deploy
   docker compose build --build-arg SIJARA_VERSION=1.0.0-rc.1
   docker compose up -d
   ```
4. Buat tabel cache bersama (`DatabaseCache`) dan verifikasi sistem:
   ```bash
   docker compose exec web python manage.py createcachetable
   docker compose exec web python manage.py check --deploy --fail-level WARNING
   ```
5. Verifikasi kesehatan publik dan diagnostik internal:
   ```bash
   curl -fsS https://sijara.instansi.go.id/healthz/
   curl -fsS -H "X-Sijara-Health-Token: <TOKEN>" https://sijara.instansi.go.id/healthz/ready/
   ```

## 3. Pembuatan Administrator Pertama & Aktivasi MFA Wajib

Jangan pernah menggunakan akun demo (`seed_s1_demo`) di `STAGING` maupun `PRODUCTION`.
```bash
docker compose exec web python manage.py createsuperuser
```
Pastikan di basis data akun tersebut memiliki `role="ADMIN"` dan `approval_status="APPROVED"`. Saat login pertama, `PrivilegedMFAEnforcementMiddleware` otomatis mewajibkan pendaftaran TOTP RFC 6238 (`/mfa/daftar/`) dan penyimpanan 8 *recovery codes* sekali pakai secara luring di brankas fisik Puskesmas.

## 4. Onboarding & Pencabutan Akses Staf/Guru

- **Onboarding:** Staf (`NAKES`, `PJ_KESWA`, `ADMIN`) atau `GURU` mendaftar melalui `/daftar/` (status default `PENDING`), lalu diverifikasi dan disetujui oleh `ADMIN` pada menu Manajemen Pengguna (`/pengguna/`). Untuk `GURU`, penugasan `SchoolMembership` wajib diikat ke sekolah tertentu.
- **Pencabutan Akses (Mutasi/Pensiun/Insiden):** Nonaktifkan akun (`is_active=False`) dan naikkan `session_version` (otomatis mencabut seluruh sesi aktif seketika tanpa mengganggu pengguna lain).

## 5. Persiapan Go-Live

Deployment teknis **terpisah** dari otorisasi klinis dan aktivasi *production purge*. Lihat `docs/PRODUCTION_READINESS_CHECKLIST.md` dan `docs/CLINICAL_VALIDATION_CHECKLIST.md`.
