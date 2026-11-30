# Dokumen Serah Terima Final — SIJARA v0.8.0 (P07 / Stage S7)

**Proyek:** SIJARA — Sistem Informasi Kesehatan Jiwa (Puskesmas Kecamatan Cilandak)  
**Versi Rilis:** `v0.8.0`  
**Status:** Selesai — Menunggu Tinjauan & Penerimaan Pemilik Proyek

---

## 1. Paket Rilis & Berkas Kunci `v0.8.0`

* **Paket Sumber Lengkap:** `sijara_v0.8.0_p07_release.zip` (bersih dari `db.sqlite3`, `private_storage/`, `.env`, `__pycache__/`, dan `.pytest_cache/`).
* **Deployment Portabel:** `deploy/Dockerfile`, `deploy/docker-compose.yml`, `deploy/entrypoint.sh`, `deploy/scripts/{backup.sh,restore.sh}`, `.env.example`.
* **CI/CD Gate:** `.github/workflows/ci.yml` (PostgreSQL 16, Ruff, Bandit, pip-audit, `check --deploy`, pytest).
* **Benchmark CLI Deterministik:** `scripts/benchmark_s7.py`.
* **Dokumentasi Lengkap:** `README.md`, `CHANGELOG.md`, `docs/ARCHITECTURE_FINAL.md`, `docs/SECURITY_AND_RBAC_AUDIT_S7.md`, `docs/PAAS_AND_DEPLOYMENT_GUIDE_S7.md`, `docs/TEST_AND_BENCHMARK_REPORT_S7.md`, `docs/USER_MANUALS_ID.md`, `docs/DEVELOPMENT_REPORT_S7.md`, `docs/PRODUCTION_READINESS_CHECKLIST.md`, `docs/KNOWN_ISSUES.md`, dan tangkapan layar `docs/screenshots_s7/`.

## 2. Langkah Lanjutan Setelah Penerimaan `v0.8.0`

1. Verifikasi lokal (`python .\manage.py migrate`, `python .\manage.py check`, `python -m pytest -vv`, `pip-audit -r requirements.txt`) dan push tag `v0.8.0` ke GitHub untuk memicu GitHub Actions CI di atas PostgreSQL 16.
2. Jalankan uji prototipe sintetis menggunakan `deploy/docker-compose.yml`.
3. Lengkapi seluruh gerbang pada `docs/PRODUCTION_READINESS_CHECKLIST.md` sebelum memproses data peserta didik nyata.
