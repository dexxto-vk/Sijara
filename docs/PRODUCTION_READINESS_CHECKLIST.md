# Daftar Periksa Kesiapan Produksi (`PRODUCTION_READINESS_CHECKLIST.md`) — SIJARA `v1.0.0-rc.1`

Dokumen ini memisahkan secara tegas **A. Gerbang Kesiapan Teknis**, **B. Gerbang Kesiapan Operasional & Infrastruktur**, dan **C. Gerbang Otorisasi Klinis & Hukum Institusi**.

---

## A. Gerbang Kesiapan Teknis (Remediasi P08.1–P08.3)

- [x] **Encrypted `CaseDocument` DR Recovery (`P08-CRIT-01`):** `verify_stored_case_document()`, `reconcile_deletions --verify-attachments`, `restore.sh`, dan `archive_services.py` terverifikasi konsisten pada dokumen terenkripsi `SIJARA_DOC_V1` + dukungan rotasi kunci sebelumnya + anti-downgrade plaintext.
- [x] **Kontrak Kunci Kriptografi Terpadu (`P08-CRIT-02`):** `config/settings/crypto_keys.py` mewajibkan 4 rahasia independen (`SECRET_KEY`, `SIJARA_MASTER_KEY`, `BACKUP_ENCRYPTION_KEY`, `DELETION_LEDGER_HMAC_KEY`) di `STAGING`/`PRODUCTION` dan konsisten di Django, `backup_crypto`, `backup.sh`, dan `restore.sh`.
- [x] **Isolasi Algoritma Produksi (`P08-CRIT-03`):** `assert_algorithm_authorized_for_scoring()` memblokir `ACTIVE_SIMULATION`, `DRAFT`, `DEACTIVATED`, dan ketidaksesuaian instrumen pada `PRODUCTION`.
- [x] **Integritas Arsip & Anti-Silent Loss (`P08-CRIT-04`):** Lampiran hilang, ZIP slip, anggota duplikat, atau kegagalan I/O menggagalkan arsip/restorasi secara atomik (`is_restored` tetap `False`).
- [x] **Consent & Validasi Usia Klinis:** `DECLINED` menyensor jawaban sejak staging; `UNKNOWN` ditahan; usia `10–18 tahun` divalidasi berdasarkan `Participant.dob` & tanggal skrining.
- [x] **Verify-Before-Delete & Worker Reliability:** `run_maintenance` memverifikasi ledger sebelum menghapus file; `ImportJob` memiliki lease/heartbeat/fencing & pemulihan stale job; staging berkas besar (>1 MB) berjalan asinkron.
- [x] **Keamanan, Privasi, & AuditLog:** Kasus terarsip *immutable*; unduh arsip dibatasi `ADMIN`/`PJ_KESWA` (POST + justifikasi + audit); `/guru/indikator-risiko/` terbatas pada `SchoolCopy`; `AuditEvent` *append-only*; `/healthz/` tanpa tulis disk.
- [ ] **Verifikasi Akhir GitHub Actions PostgreSQL 16 & Selenium E2E pada SHA Kandidat Final (`PENDING CI`).**

## B. Gerbang Kesiapan Operasional & Infrastruktur

- [ ] Server produksi berlokasi di Indonesia dengan TLS 1.2/1.3 reverse proxy & 4 volume persisten terpisah (`pgdata`, `private_storage`, `archives`, `external_governance`).
- [ ] Jadwal backup harian (`deploy/scripts/backup.sh`) + replikasi independen `deletion_ledger.jsonl` & checkpoint aktif serta teruji latihan restore di Staging.
- [ ] Monitoring `/healthz/` dan `/healthz/ready/` (dengan `HEALTH_DIAGNOSTICS_TOKEN`) + alerting disk/worker/backup aktif.
- [ ] Akun `ADMIN` & `PJ_KESWA` nyata telah mengaktifkan MFA TOTP (`REQUIRE_PRIVILEGED_MFA=True`) pada basis data produksi yang 100% kosong dari data sintetis.

## C. Gerbang Otorisasi Klinis & Hukum Institusi (Wajib Keputusan Pimpinan)

- [ ] Verifikasi resmi Buku Saku Skrining Kesehatan Jiwa 2026 oleh PJ Kesehatan Jiwa (`docs/CLINICAL_VALIDATION_CHECKLIST.md`).
- [ ] `clinical_sign_off` oleh akun `PJ_KESWA` dan aktivasi terpisah `ACTIVE_PRODUCTION` oleh `ADMIN`.
- [ ] Pengesahan DPIA UU PDP (`docs/DPIA_TEMPLATE.md`), SOP insiden 3x24 jam (`docs/INCIDENT_RESPONSE_PLAN.md`), dan ketetapan hukum masa retensi RME 25 tahun (`RetentionPolicy.production_purge_approved` tetap `False`).
