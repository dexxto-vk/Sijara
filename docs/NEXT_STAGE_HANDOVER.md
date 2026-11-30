# Serah Terima Tahap Berikutnya (Handover S6 → S7) — SIJARA v0.7.0

Dokumen ini merangkum kondisi akhir repositori **SIJARA `v0.7.0`** setelah penyelesaian **Stage S6: Data Retention, Archive & Governance Engine**, beserta prasyarat sebelum melangkah ke tahap berikutnya (**P07 / S7**).

---

## 1. Status Baseline Saat Ini (`v0.7.0`)

| Tahap | Versi | Status | Cakupan Utama |
|---|---|---|---|
| S1 | `v0.2.0` | Diterima | Fondasi Django 5.2 LTS, Auth, RBAC 4 peran, enkripsi NIK, AuditLog |
| S2 & S2.1 | `v0.3.1` | Diterima | Master data sekolah/peserta, impor Excel/CSV, mapping Q1–Q11 |
| S3 | `v0.4.0` | Diterima | Clinical Scoring Engine MMYS 10–18 + tata kelola 5 tahap (mode simulasi) |
| S4 | `v0.5.0` | Diterima | Case Tracking (`apps/cases`), Documentation (`apps/documentation`), Notifications |
| S5 | `v0.6.0` | Diterima | Analytics Dashboard (`apps/analytics`), Chart.js lokal, `n < 5` + complementary suppression, Report Builder & immutable `ReportRun` |
| **S6** | **`v0.7.0`** | **Selesai — Menunggu Penerimaan** | **Data Retention, Archive & Governance (`apps/retention`), AES-256-GCM arsip terpisah, 2-layer purge, restorasi arsip, retensi file ReportRun 7d/90d, DeletionManifest** |

- **Status Uji Otomatis:** `65/65` tes lulus dalam `4.45s` (`python -m pytest -vv`, 60 tes regresi S1–S5 + 5 suite uji S6).
- **Kebersihan Basis Data:** Aplikasi siap dimulai dari basis data kosong/bersih tanpa data uji tertinggal; seluruh pengujian menggunakan data sintetis 100%.

---

## 2. Modul & Berkas Kunci Baru di S6

- `apps/retention/crypto.py` — Enkripsi/dekripsi AES-256-GCM berversi (`SIJARA_ARC_V1`), pemisahan `ARCHIVE_ENCRYPTION_KEY`, dukungan rotasi kunci (`ARCHIVE_ENCRYPTION_KEY_PREVIOUS`), verifikasi SHA-256 luar & dalam.
- `apps/retention/models.py` — `RetentionPolicy`, `LegalHold`, `RetentionBatch`, `RetentionExport`, `ArchiveRecord`, `LifecycleEvent` (*append-only*), `DeletionManifest`.
- `apps/retention/policies.py` — Evaluator retensi 2 tahun kalender berbasis dependensi (`ACTIVE`, `ELIGIBLE_FOR_PURGE`, `ARCHIVABLE_UNRESOLVED_CASE`, `HELD_BY_LEGAL_HOLD`, `REVIEW_REQUIRED`).
- `apps/retention/archive_services.py` — Pengarsipan kasus *unresolved* + restorasi terkendali (`ADMIN`/`PJ_KESWA`, mencegah duplikasi).
- `apps/retention/export_services.py` — Pembuatan & verifikasi paket ekspor pra-purge (`EXPORT_COMPLETED` + SHA-256).
- `apps/retention/purge_services.py` — `Purge Preview` (dry-run + snapshot SHA-256), eksekusi purge 2 lapis dengan revalidasi kandidat, pencatatan `DeletionManifest`, serta pembersihan file `ReportRun` kedaluwarsa (7 hari sensitif / 90 hari non-sensitif).
- `templates/retention/{dashboard.html, archives.html, policy.html}` — Antarmuka Bahasa Indonesia untuk staf Puskesmas (`GURU` diblokir HTTP 403).

---

## 3. Prasyarat Sebelum Memulai P07 / Tahap Berikutnya

1. **Verifikasi Lokal oleh Pemilik Proyek:**
   - Ekstrak `sijara_p06_s6_handover.zip`, jalankan `python .\manage.py migrate`, `python .\manage.py check`, dan `python -m pytest -vv` di mesin lokal (dan bila tersedia, verifikasi di PostgreSQL 16).
   - Tinjau antarmuka `/retensi/`, `/retensi/arsip/`, dan `/retensi/kebijakan/`.
2. **Konfirmasi Penerimaan P06 (`v0.7.0`):**
   - Pengembangan P07 tidak akan dimulai sebelum pemilik proyek menyatakan P06 diterima dan memberikan spesifikasi resmi P07 (mis. pengerasan keamanan/deployment produksi, otomasi scheduler, atau perluasan instrumen skrining).
