# Panduan Deployment, Perbandingan PaaS & Disaster Recovery — SIJARA v0.8.0

**Tanggal Akses Sumber Resmi PaaS:** 30 November 2026  
**Baseline Deployment Portabel:** Docker + Docker Compose (`PostgreSQL 16`, `Gunicorn`, `WhiteNoise` khusus static, volume persisten `PRIVATE_STORAGE_ROOT`).

> **Peringatan Tata Kelola:** Kesiapan deployment teknis pada P07 (`v0.8.0`) **terpisah** dari otorisasi penggunaan data klinis nyata. Aktivasi produksi MMYS dan `RetentionPolicy.production_purge_approved` tetap **diblokir** hingga persetujuan klinis PJ Keswa dan persetujuan formal pimpinan Puskesmas.

---

## 1. Matriks Perbandingan Opsi Hosting / PaaS Hemat Biaya (Sumber Resmi, Diakses 30 Nov 2026)

| Penyedia | PostgreSQL | Penyimpanan Persisten (`PRIVATE_STORAGE_ROOT`) | Model Harga & Free Tier | Backup & HTTPS | Batasan Penting untuk SIJARA |
|---|---|---|---|---|---|
| **Render** ([Free Tier](https://render.com/docs/free), [Disks](https://render.com/docs/disks), [Pricing](https://render.com/pricing)) | Render Postgres managed; storage berbayar mulai `$0.30/GB` | **Persistent Disk TIDAK tersedia di Free web services** (wajib layanan berbayar; disk mulai `$0.25/GB-bulan`) | Free tier tersedia untuk web/Postgres uji, namun *spin-down* dan tanpa persistent disk | HTTPS otomatis; ekspor logis & PITR untuk paket Postgres berbayar | Free tier **tidak cocok** untuk menyimpan `PRIVATE_STORAGE_ROOT` persisten; perlu paket berbayar atau object storage terenkripsi. |
| **Railway** ([Pricing](https://railway.com/pricing), [Volumes](https://docs.railway.com/volumes/reference), [Postgres](https://docs.railway.com/databases/postgresql)) | Template resmi PostgreSQL berjalan di atas persistent volume | **Mendukung Persistent Volumes** (paket pemula hingga `0.5 GB` volume; paket Pro hingga `1 TB`) | Paket pemula menyertakan kredit pemakaian `$1/bulan` (wake on request) + bayar sesuai CPU/RAM/volume | HTTPS otomatis; backup volume manual & terjadwal serta PITR untuk Postgres ([Databases](https://docs.railway.com/databases)) | Volume hanya dapat di-mount pada 1 replika sekaligus; perlu penyesuaian jika memakai banyak replika web. |
| **Fly.io** ([Pricing](https://fly.io/pricing/), [Resource Pricing](https://docs.fly.io/about/pricing), [Managed Postgres](https://docs.fly.io/postgres), [Volumes](https://docs.fly.io/volumes/overview)) | Fly Managed Postgres (Starter mulai `$72/bulan`) atau Unmanaged Postgres di atas Machines + Volumes | **Fly Volumes** terikat per-Machine/region | Kredit/paket mulai `$5` mencakup Machines, volumes, bandwidth & Developer Managed Postgres (sesuai halaman harga resmi) | HTTPS otomatis; snapshot volume & backup pada Managed Postgres | Volume bersifat *single-region* dan terikat ke 1 Machine; perlu strategi backup off-machine yang disiplin. |
| **VPS Self-Hosted / DigitalOcean Droplet + Docker Compose** ([Droplets](https://www.digitalocean.com/products/droplets), [Managed DB](https://www.digitalocean.com/pricing/managed-databases)) | PostgreSQL 16 di Docker Compose (dalam VPS) atau Managed PostgreSQL mulai `$15/bulan` | **Filesystem & Docker Volume persisten penuh** di server/VPS (`sijara_private_storage`) | Droplet mulai `$4/bulan` (prototipe/staging) atau server lokal Puskesmas/Dinkes tanpa biaya langganan cloud | Reverse proxy HTTPS (Caddy/Nginx + Let's Encrypt); `backup.sh` + snapshot VPS | Membutuhkan pemeliharaan OS & jadwal cron `backup.sh`, namun memberi **kendali penuh atas data kesehatan & penyimpanan privat**. |

**Rekomendasi untuk Prototipe Sintetis SIJARA:** Gunakan **Docker + Docker Compose** di server lokal Puskesmas atau VPS Linux hemat biaya (dengan reverse proxy HTTPS) agar `PRIVATE_STORAGE_ROOT` benar-benar persisten dan terisolasi, tanpa bergantung pada *ephemeral filesystem* free-tier PaaS.

---

## 2. Panduan Deployment Portabel (Docker + Docker Compose)

1. Salin `.env.example` menjadi `.env` di direktori root `sijara/` dan isi seluruh kunci kriptografi secara unik (`SECRET_KEY`, `POSTGRES_PASSWORD`, `NIK_ENCRYPTION_KEY`, `NIK_HASH_PEPPER`, `ARCHIVE_ENCRYPTION_KEY`, `MFA_ENCRYPTION_KEY`).
2. Pastikan `DJANGO_SETTINGS_MODULE=config.settings.simulation` untuk prototipe sintetis (atau `config.settings.staging` / `config.settings.production` jika mengaktifkan HTTPS & MFA wajib).
3. Jalankan stack:
   ```bash
   cd deploy
   docker compose up -d --build
   ```
4. Verifikasi kesehatan layanan:
   ```bash
   curl -fsS http://127.0.0.1:8000/healthz/
   ```
   Respons normal: `{"status": "ok", "database": "ok", "private_storage": "ok", "environment": "SIMULATION", "version": "0.8.0"}`.
5. **Isolasi Penyimpanan Privat:** WhiteNoise hanya melayani `/static/` (`STATIC_ROOT`). Volume `sijara_private_storage` (`/data/private_storage`) **tidak pernah** diekspos melalui WhiteNoise maupun URL publik.

---

## 3. Bukti Uji Backup & Restore Nyata (Disaster Recovery Verification)

Pengujian restorasi nyata dijalankan pada **30 November 2026** di lingkungan terisolasi menggunakan **PostgreSQL 15.20** + `deploy/scripts/backup.sh` dan `deploy/scripts/restore.sh`:

1. **Seed Terisolasi:** Membuat database `sijara_dr_test`, migrasi penuh, menyisipkan 1 sekolah sintetis (`NPSN 20107777`) dan 1 berkas arsip terenkripsi uji di `PRIVATE_STORAGE_ROOT/archives/sample_encrypted.arc`.
2. **Eksekusi `backup.sh`:** Menghasilkan `database.dump` (`pg_dump --format=custom`), `private_storage.tar.gz`, dan `SHA256SUMS.txt` tanpa menyertakan `.env` maupun kunci enkripsi.
3. **Simulasi Bencana:** Menghapus total database (`dropdb` + `createdb` kosong) dan menghapus direktori `PRIVATE_STORAGE_ROOT`.
4. **Eksekusi `restore.sh`:** Verifikasi `sha256sum -c SHA256SUMS.txt` lulus (`database.dump: OK`, `private_storage.tar.gz: OK`), `pg_restore` selesai bersih, dan direktori privat dipulihkan.
5. **Verifikasi Akhir:** `DR_VERIFY_OK schools=1 archive_file_ok=True`.

### Parameter Operasional Backup & Recovery yang Direkomendasikan
- **Frekuensi Backup:** Harian otomatis (01:00 WIB) untuk PostgreSQL + `PRIVATE_STORAGE_ROOT`, ditambah backup *pre-purge* wajib sebelum setiap rollover tahunan.
- **Retensi Backup:** Default 30 hari (dapat disesuaikan di `RetentionPolicy.backup_retention_days`), dengan **rekonsiliasi `DeletionManifest` wajib** setiap kali restore dilakukan dari *snapshot* yang lebih lama dari jadwal purge terakhir.
- **Target RPO / RTO Prototipe & Awal Produksi:** RPO ≤ 24 jam (harian), RTO ≤ 2 jam.
- **Pemulihan Kunci Enkripsi:** `NIK_ENCRYPTION_KEY`, `ARCHIVE_ENCRYPTION_KEY`, dan `MFA_ENCRYPTION_KEY` disimpan terpisah di *secret manager* / brankas kunci offline Administrator — **tidak pernah** dibundel ke dalam file backup.
