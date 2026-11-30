# Laporan Pengujian SIJARA — Tahap S4 (P04: Case Tracking & Documentation Management)

- **Versi:** `0.5.0`
- **Tanggal Uji:** `30/11/2026`
- **Lingkungan Uji Otomatis:** Linux 6.12, Python 3.11.2, Django 5.2.19, `pytest 9.2.0` (`config.settings.test`, SQLite in-memory).
- **Status Akhir:** **55/55 pengujian lulus (100%)** dalam `3.15s` — terdiri dari **51 tes regresi S1–S3** dan **4 suite skenario end-to-end S4 (`tests/test_p04_s4_cases.py`)**. `python3 manage.py check` melaporkan `0 issues`.

---

## 1. Cakupan Uji S4 (`tests/test_p04_s4_cases.py`)

| Skenario Uji | Hasil | Cakupan Verifikasi |
|---|---|---|
| `test_p04_case_creation_q7_q11_snapshot_dedup_and_historical_preservation` | Lulus | Pembukaan 1 kasus dari hasil skrining (`PENDING_REVIEW`, *"Menunggu Penilaian Prioritas Staf"*), snapshot `Q7–Q11` (*positive/negative/missing/invalid*), `safety_assessment_flag` untuk `Q8–Q10`, pencegahan duplikasi, episode tambahan dengan alasan wajib, dan perlindungan snapshot historis saat skrining direkalkulasi versi algoritma baru |
| `test_p04_workflow_closure_guard_reopening_and_pj_keswa_notification` | Lulus | Penilaian prioritas staf, blokir transisi tak sah, blokir penutupan tanpa `FollowUpRecord`, penutupan sah, blokir `REOPEN` oleh Nakes lain, `REOPEN` oleh Nakes penanggung jawab memicu `CaseStatusTransition(is_reopen=True)` + notifikasi otomatis ke `PJ_KESWA`, serta notifikasi pengalihan penugasan |
| `test_p04_private_attachments_validation_sanitized_school_copy_and_teacher_isolation` | Lulus | Penolakan `.exe`/PNG palsu/PDF rusak via Pillow & `pypdf`, unggah PNG/PDF ke `PRIVATE_STORAGE_ROOT` default `HEALTHCARE_ONLY`, penggantian dokumen menjaga versi lama, blokir mutasi langsung dokumen klinis ke `AUTHORIZED_SCHOOL_VIEW`, penerbitan salinan tersanitasi terpisah, serta uji unduh HTTP 200 (Guru sekolah sendiri) vs HTTP 403 (dokumen klinis asli & sekolah lain) |
| `test_p04_referrals_search_export_rbac_and_all_11_pages` | Lulus | Progres rujukan (kontak keluarga, diterima fasilitas, hasil wajib sebelum `COMPLETED`), pencarian gabungan & timeline, export CSV standar oleh Nakes (injeksi formula `=SUM` dinetralkan, NIK tersembunyi), blokir sensitif untuk Nakes & blokir total untuk Guru, export XLSX sensitif oleh PJ Keswa (wajib justifikasi, dekripsi NIK eksplisit, tercatat di `AuditLog`), serta cek HTTP 200 semua 11 halaman UI untuk staf & HTTP 403 untuk Guru |
| Regresi S1, S2, S2.1 & S3 | 51/51 Lulus | Seluruh fitur otentikasi, RBAC, AES-256-GCM NIK, import/rollback, dan mesin skoring MMYS 8+8 pola tetap utuh |

---

## 2. Catatan Kejujuran Lingkungan Uji

- Seluruh 55 pengujian otomatis di sandbox berjalan menggunakan **SQLite in-memory** (`config.settings.test`) karena layanan PostgreSQL 16 tidak aktif di kontainer sandbox. Pengujian PostgreSQL 16 nyata tetap direkomendasikan via Docker Compose di mesin lokal.
- *Screenshot* 4 halaman nyata (`docs/screenshots_s4/*.png`) dirender dari output HTML autentik Django test client menggunakan data sintetis melalui `WeasyPrint` + `pdftoppm` karena Chromium headless di kontainer sandbox mengalami batas waktu *sandbox/dbus*.
- Mode simulasi S3 tetap berlaku penuh; tidak ada data pasien nyata yang digunakan selama pengembangan maupun pengujian.
