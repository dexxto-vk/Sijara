# SIJARA — Sistem Informasi Kesehatan Jiwa (`v1.0.0-rc.1`)

**Instansi:** Puskesmas Kecamatan Cilandak  
**Arsitektur:** Django 5.2 LTS Modular Monolith · PostgreSQL 16 · Gunicorn · DB-Backed Import Worker · WhiteNoise (Static Only)  
**Status Kandidat `v1.0.0-rc.1`:** **Kandidat Pra-Produksi untuk Audit Independen Final** (seluruh remediasi teknis P08.1–P08.3 selesai; aktivasi produksi klinis MMYS, *production purge*, dan DPIA tetap menunggu verifikasi auditor independen & persetujuan resmi institusi).

---

## Ringkasan Modul (Stage S1–S7)

* **S1 (`v0.2.0`) — Fondasi & RBAC:** Autentikasi email, persetujuan Admin, 4 peran (`ADMIN`, `PJ_KESWA`, `NAKES`, `GURU`), enkripsi NIK AES-256-GCM + HMAC-SHA256 peppered hash, `AuditLog`.
* **S2 & S2.1 (`v0.3.1`) — Master Data & Smart Import:** Master sekolah & alias, identitas peserta, target agregat/individual, impor multi-sheet Excel/CSV dengan anti-ZIP-bomb, duplikasi 4-tier, dan rollback aman.
* **S3 (`v0.4.0`) — Clinical Scoring Engine:** MMYS 10–18 tahun (ekstensibel ke PHQ-4, SRQ-20, EPDS), versi algoritma *immutable*, lifecycle 5 tahap, indikator risiko Q7–Q11 terpisah, isolasi Portal Guru.
* **S4 (`v0.5.0`) — Case Tracking & Documentation:** Registrasi kasus tindak lanjut, penugasan staf, prioritas manual, lampiran privat (validasi Pillow/pypdf), salinan sekolah tersanitasi, rujukan, dan notifikasi non-klinis.
* **S5 (`v0.6.0`) — Analytics & Reporting:** Dashboard Puskesmas & Guru, Chart.js 4.4.7 lokal, proteksi `n < 5` + *complementary suppression* backend, 3 mode denominator cakupan, Custom Report Builder, `ReportRun` *immutable*.
* **S6 (`v0.7.0`) — Data Retention & Archive:** Retensi 2 tahun kalender, arsip kasus *unresolved* terenkripsi AES-256-GCM terpisah (`ARCHIVE_ENCRYPTION_KEY` + rotasi), purge 2 lapis (`production_purge_approved=False`), `DeletionManifest`, retensi file `ReportRun` (7 hari sensitif / 90 hari non-sensitif).
* **S7 (`v0.8.2`–`v0.8.3`) — Security, QA & Deployment:** Privileged TOTP MFA RFC 6238 (`ADMIN`/`PJ_KESWA`, `MFA_ENCRYPTION_KEY` AES-256-GCM, 8 recovery codes sekali pakai, anti-replay, rate limit), CSP ketat berbasis nonce tanpa CDN eksternal (Bootstrap 5.3.3, HTMX 2.0.4, Chart.js 4.4.7 lokal), pemisahan 6 konfigurasi lingkungan (`local/simulation/staging/production/test`), shared `DatabaseCache`, `/healthz/`, Docker + Docker Compose PostgreSQL 16, skrip backup/restore terverifikasi SHA-256, external deletion ledger, dan CI/CD GitHub Actions.
* **Remediasi Pra-Produksi (`v0.9.1`–`v1.0.0-rc.1`):** Pemulihan DR terenkripsi `CaseDocument` (`SIJARA_DOC_V1` + anti-downgrade), kontrak 4 kunci independen seragam (`crypto_keys.py`/`backup.sh`/`restore.sh`), isolasi penuh algoritma klinis `PRODUCTION`, integritas arsip anti-silent-loss & konsistensi `ARCHIVE_ROOT`, perlindungan consent `DECLINED`/`UNKNOWN` & validasi usia klinis `10–18` tahun, *verify-before-delete* `run_maintenance`, rotasi kunci menyeluruh `rotate_crypto_keys`, keandalan worker (lease/heartbeat/fencing/async staging), immutabilitas kasus terarsip & `AuditEvent`, RBAC unduh arsip, privasi `/guru/indikator-risiko/` berbasis `SchoolCopy`, `/healthz/` bebas tulis disk + `/healthz/ready/`, dan dokumentasi operasional lengkap.

---

## Menjalankan Cepat di Lokal

```bash
cp .env.example .env
pip install -r requirements-dev.txt
python manage.py migrate
python manage.py check
python -m pytest -vv
python manage.py runserver
# Opsional (terminal terpisah untuk impor >500 baris & pemeliharaan berkala):
python manage.py run_import_worker
```

## Menjalankan dengan Docker Compose (PostgreSQL 16 + Gunicorn)

```bash
cp .env.example .env
# Isi POSTGRES_PASSWORD dan kunci kriptografi unik di .env
cd deploy
docker compose up -d --build
curl -fsS http://127.0.0.1:8000/healthz/
```

## Indeks Dokumentasi Utama (`docs/`)

* `docs/ARCHITECTURE_FINAL.md` — Diagram arsitektur final & skema modul
* `docs/DATABASE_SCHEMA.md` & `docs/API_REFERENCE.md` — Skema basis data & referensi endpoint
* `docs/SECURITY_AND_RBAC_AUDIT_S7.md` — Audit keamanan OWASP, RBAC 4 peran, MFA & dependensi
* `docs/DATA_GOVERNANCE_POLICY.md` & `docs/BACKUP_AND_RESTORE_GOVERNANCE.md` — Kebijakan retensi, enkripsi & DR
* `docs/PAAS_AND_DEPLOYMENT_GUIDE_S7.md` — Matriks perbandingan PaaS, panduan Docker & uji DR
* `docs/USER_MANUALS_ID.md` — Panduan Administrator, Nakes/PJ Keswa, Guru & Troubleshooting
* `docs/PRODUCTION_READINESS_CHECKLIST.md` & `docs/KNOWN_ISSUES.md` — Gerbang pra-produksi & batasan lingkungan
* `docs/archive/` — Arsip laporan historis pengembangan, pengujian, dan serah terima Stage S1–S7 (`v0.2.0`–`v0.8.3`)
