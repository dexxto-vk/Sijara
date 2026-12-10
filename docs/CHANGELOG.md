# Changelog SIJARA

Seluruh riwayat rilis utama SIJARA (Puskesmas Kecamatan Cilandak).

## `v1.0.0-rc.3` (Remediasi Penuh Audit Independen P09.2 atas `285fede` — 2026-12-08)
- Menutup seluruh 5 temuan **GAGAL** (`P09-01`, `P09-02`, `P09-04`, `P09-07`, `P09-08`) dan 3 temuan **PARSIAL** (`P09-05`, `P09-06`, `P09-09`) sambil mempertahankan `P09-03` dan 64/64 fixture MMYS V.1: parser persetujuan allowlist ketat tanpa regex longgar, isolasi Guru BK berbasis `assigned_school_counselor` + HTTP 403 + eksklusi `DECLINED`, jenis responden wajib eksplisit (`UNSPECIFIED` bila kosong) + perbaikan `audit_consent_and_age_records`, batas usia per versi algoritma (`10–18` untuk versi lama), pelestarian UUID/pembuat asli/timestamp historis pada pemulihan arsip, verifikasi `--archive-inventory` *fail-closed* pada `backup_crypto` CLI/`backup.sh` + rollback terpadu Phase 3d pada `restore.sh`, penyatuan lock & verifikasi ledger di `purge_expired_report_run_files()` (memblokir bypass dashboard POST), serta UI otorisasi Guru BK di `cases/detail.html` dan metrik longitudinal di `analytics/master_dashboard.html`.

## `v1.0.0-rc.2` (Remediasi Audit Independen P09 — 2026-12-08)
- Menutup seluruh 9 temuan Audit Independen P09 (`P09-01` s.d. `P09-09`): parser persetujuan ketat + lock reload + eksklusi ekspor `DECLINED`, konsistensi izin individual Portal Guru, gerbang persetujuan ganda Q7–Q11 + isolasi kelengkapan inti, daftar nilai pasti jenis responden + validasi dua arah 7–9/10–18, migrasi upgrade eksplisit `screening.0005`, pemulihan arsip *lossless* termasuk Q8 & `SchoolSupportAuthorization`, cross-check `ArchiveRecord` pada backup/reconcile + rollback terpadu `restore.sh`, penyatuan verifikasi ledger `purge_expired_reports`, serta rute HTTP Guru BK & pembaruan `CLINICAL_VALIDATION_CHECKLIST.md`.

## `v1.0.0-rc.1` (Kandidat Audit Independen Final + Addendum Klinis Kemenkes RI 2026 — 2026-12-07)
- Konsolidasi penuh remediasi **P08.1 (`v0.9.1`)**, **P08.2 (`v0.9.2`)**, dan **P08.3 (`v0.9.3`)** pada satu sumber versi tunggal (`config/version.py`).
- Keselarasan referensi klinis *Buku Saku Skrining Kesehatan Jiwa pada Anak dan Remaja* (Kemenkes RI 2026): redaksi verbatim MMYS V.1, fixture independen 64 kasus lintas seluruh jalur, usia 7–18 tahun (7–9 perwakilan & 10–18 mandiri), pemisahan Q7–Q11, tindak lanjut Paket I/II/Konseling/Rujukan, riwayat skrining longitudinal, otorisasi pendampingan Guru BK, stub backlog `ASSIST`/`SDQ`, 5 tahap otorisasi klinis, dan `docs/CLINICAL_REFERENCE_VALIDATION_MMYS_2026.md`.
- Penyusunan paket serah terima kandidat (`source.zip`, `verification_artifacts.zip`, `documentation.zip`, `SHA256SUMS.txt`, `RELEASE_MANIFEST.json`, `FINAL_AUDIT_HANDOVER.md`).

## `v0.9.3` — P08.3 Operational & Infrastructure Readiness
- Memperbaiki `GET /healthz/` agar bebas tulis/hapus disk per request dan tidak membocorkan metadata lingkungan/versi publik.
- Menambahkan `GET /healthz/ready/` terbatas (`ADMIN` / `X-Sijara-Health-Token`) dengan telemetri DB, storage, `ARCHIVE_ROOT`, backlog worker, heartbeat, maintenance terakhir, deletion ledger, dan penggunaan disk.
- Menambahkan `healthcheck` worker, rotasi log JSON Docker, konsistensi volume `ARCHIVE_ROOT`, dan memperbaiki uji DR `.github/workflows/ci.yml` agar menggunakan `upload_case_document()` nyata.
- Melengkapi 23 dokumen operasional, runbook DR/rotasi kunci, DPIA, SOP insiden 3x24 jam UU PDP, dan daftar periksa validasi klinis.

## `v0.9.2` — P08.2 Security, Privacy, Integrity, Concurrency & Key Rotation
- Menambahkan `rotate_crypto_keys` (memanfaatkan `rotate_nik_keys` tanpa duplikasi) dengan `--dry-run`, batch transaksional, idempotensi, dukungan `NIK_HASH_PEPPER_PREVIOUS` & `SIJARA_MASTER_KEY_PREVIOUS`, serta rotasi MFA, `CaseDocument`, `ArchiveRecord`, dan backup historis.
- Menambahkan lease, heartbeat, *fencing token*, *stale-job reaper* (`reclaim_stale_import_jobs`), pemulihan crash pasca-commit, staging asinkron berkas besar (>1 MB), dan penjadwalan maintenance anti-starvation pada `run_import_worker`.
- Menambahkan constraint unik `uq_case_source_screening_episode`, `select_for_update()` pada pembukaan kasus/transfer sekolah/rollback, serta immutabilitas penuh kasus terarsip (`is_archived=True`).
- Membatasi unduhan paket arsip klinis hanya untuk `ADMIN`/`PJ_KESWA` via POST + justifikasi wajib + `AuditLog`.
- Mengamankan `/guru/indikator-risiko/` agar hanya menampilkan ringkasan terproteksi `n < 5` dan identitas siswa yang memiliki `SchoolCopy` terotorisasi Puskesmas.
- Menjadikan `AuditEvent` *append-only* di ORM & Django Admin, menonaktifkan `/django-admin/` secara default di staging/production, menambahkan `Cache-Control: no-store, private`, dan menambahkan pencarian peserta server-side (`/peserta/cari-pilihan/`).

## `v0.9.1` — P08.1 Critical Remediation, Clinical Safety, Consent & DR
- **P08-CRIT-01:** Memperbaiki verifikasi `CaseDocument` terenkripsi `SIJARA_DOC_V1` secara terpusat (`verify_stored_case_document`) di `reconcile_deletions --verify-attachments`, `restore.sh`, dan `archive_services.py` dengan dukungan previous key, legacy plaintext sah, dan anti-downgrade.
- **P08-CRIT-02:** Menyelaraskan kontrak kunci kriptografi (4 rahasia independen di staging/production) antara Django, `backup_crypto.py`, `deletion_ledger.py`, `backup.sh`, `restore.sh`, dan `.env.example`.
- **P08-CRIT-03:** Memperbaiki isolasi algoritma klinis `PRODUCTION` (`assert_algorithm_authorized_for_scoring`), memblokir `ACTIVE_SIMULATION`/`DRAFT`/mismatch instrumen/same-user approval, dan menambah `rules_integrity_hash`.
- **P08-CRIT-04:** Memblokir pembuatan/restorasi arsip dengan lampiran hilang, ZIP slip, atau duplikat anggota ZIP; menjaga enkripsi lampiran & rollback berkas atomik saat gagal.
- Menegakkan perlindungan consent (`DECLINED` sensor penuh sejak staging, `UNKNOWN` ditahan, `audit_consent_and_age_records`), validasi usia klinis `Participant.dob` (`10–18 tahun`), konsistensi `ARCHIVE_ROOT`, dan *verify-before-delete* pada `run_maintenance`.

## `v0.9.0` dan Rilis Sebelumnya (`v0.2.0` – `v0.8.3`)
- Lihat arsip riwayat lengkap di `docs/archive/` dan riwayat Git tag `v0.4.0`–`v0.9.0`.
