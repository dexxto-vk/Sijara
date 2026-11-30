# Daftar Periksa Kesiapan Produksi (Production Readiness Checklist) — SIJARA v0.8.0

Dokumen ini memisahkan secara tegas **A. Kesiapan Deployment Teknis** dan **B. Otorisasi Produksi Klinis**.

---

## A. Gerbang Kesiapan Deployment Teknis

- [ ] **PostgreSQL 16 Terverifikasi:** Menjalankan migrasi dan `python -m pytest -vv` (68/68 tes) langsung di atas **PostgreSQL 16** (melalui GitHub Actions CI `.github/workflows/ci.yml` atau Docker Compose target).
- [ ] **Audit Dependensi (`pip-audit`):** Menjalankan `pip-audit -r requirements.txt` di jaringan non-sandbox / CI dengan 0 kerentanan kritis/tinggi terbuka.
- [ ] **Konfigurasi Lingkungan `production`:** `DJANGO_SETTINGS_MODULE=config.settings.production`, `DEBUG=False`, `ALLOWED_HOSTS` & `CSRF_TRUSTED_ORIGINS` ketat, reverse proxy HTTPS aktif, `python manage.py check --deploy --fail-level WARNING` = 0 peringatan.
- [ ] **Pemisahan 3 Kunci Kriptografi di Secret Manager:** `NIK_ENCRYPTION_KEY`, `ARCHIVE_ENCRYPTION_KEY`, dan `MFA_ENCRYPTION_KEY` (plus `NIK_HASH_PEPPER` & `SECRET_KEY`) unik, berbeda satu sama lain, tidak pernah masuk Git atau paket backup.
- [ ] **MFA Privileged Aktif:** `REQUIRE_PRIVILEGED_MFA=True`, seluruh akun `ADMIN` dan `PJ_KESWA` telah mendaftar TOTP MFA dan menyimpan 8 kode pemulihan secara aman.
- [ ] **Penyimpanan Privat Persisten:** Volume `PRIVATE_STORAGE_ROOT` terisolasi dari WhiteNoise/static publik dan `/healthz/` mengembalikan HTTP 200.
- [ ] **Jadwal Backup & Uji Restore Staging:** Cron `deploy/scripts/backup.sh` aktif harian dan SOP rekonsiliasi `DeletionManifest` telah diuji tim operasional.

---

## B. Gerbang Otorisasi Produksi Klinis (Terpisah dari Deployment Teknis)

- [ ] **Verifikasi Referensi Klinis 2026:** Buku pedoman skrining 2026 dan aturan skoring MMYS 10–18 telah ditinjau resmi.
- [ ] **Sign-off Klinis PJ Keswa:** PJ Kesehatan Jiwa memberikan *sign-off* klinis terdokumentasi di sistem.
- [ ] **Aktivasi Produksi Algoritma oleh ADMIN:** Administrator melakukan aktivasi produksi (`ACTIVE_PRODUCTION`) secara terpisah setelah *sign-off* PJ Keswa.
- [ ] **Persetujuan Formal Production Purge:** `RetentionPolicy.production_purge_approved` tetap `False` hingga persetujuan formal pimpinan & tim tata kelola Puskesmas Kecamatan Cilandak.
- [ ] **Basis Data Bersih:** Seluruh data sintetis dihapus sehingga produksi dimulai dari basis data kosong yang bersih.
