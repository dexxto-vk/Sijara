# Arsitektur Final & Skema Basis Data — SIJARA v0.8.0

Dokumen ini memaparkan hasil audit arsitektur menyeluruh **SIJARA (Sistem Informasi Kesehatan Jiwa — Puskesmas Kecamatan Cilandak)** pada versi `v0.8.0` (Stage S1–S7).

---

## 1. Diagram Arsitektur Sistem Final

```mermaid
flowchart TB
    subgraph Client["Peramban Pengguna (Desktop / Tablet / Mobile — Zero External CDN)"]
        UI["HTML + Bootstrap 5.3.3 Lokal + HTMX 2.0.4 Lokal + Chart.js 4.4.7 Lokal"]
    end

    subgraph Edge["Keamanan HTTP & Middleware (config/settings/*)"]
        WN["WhiteNoiseMiddleware (Static Only)"]
        CSP["SecurityHeadersAndCSPMiddleware (Nonce CSP, HSTS, XFO)"]
        MFA["PrivilegedMFAEnforcementMiddleware (ADMIN & PJ_KESWA)"]
        HZ["/healthz/ Health Check"]
    end

    subgraph Monolith["SIJARA Django 5.2 LTS Modular Monolith"]
        ACC["apps/accounts (Auth, RBAC 4 Peran, TOTP MFA AES-256-GCM)"]
        SCH["apps/schools (Master Sekolah, Alias, Isolasi Guru)"]
        PAR["apps/participants (Identitas Peserta, Enkripsi NIK AES-256-GCM, Skrining)"]
        IMP["apps/imports (Impor Excel/CSV, Magic-Byte, ZIP-Bomb Guard, Rollback)"]
        SCR["apps/screening (Scoring Engine MMYS 10–18, Lifecycle 5 Tahap, Q7–Q11)"]
        CAS["apps/cases (Kasus Tindak Lanjut, Prioritas, Rujukan, Ekspor Terkendali)"]
        DOC["apps/documentation (Catatan Klinis, Lampiran Privat, Salinan Sekolah Tersanitasi)"]
        NOT["apps/notifications (Notifikasi Non-Klinis Internal)"]
        ANA["apps/analytics (Dashboard, n<5 + Complementary Suppression, Report Builder, ReportRun)"]
        RET["apps/retention (Retensi 2 Tahun, Arsip AES-256-GCM, Purge 2-Lapis, DeletionManifest)"]
        AUD["apps/audit & apps/lifecycle (Append-Only AuditLog & LifecycleEvent)"]
    end

    subgraph Storage["Penyimpanan Terpusat & Terisolasi"]
        PG[("PostgreSQL 16 (Basis Data Operasional + DatabaseCache Bersama)")]
        PRIV["PRIVATE_STORAGE_ROOT (Arsip Terenkripsi, Ekspor, Lampiran, ReportRun — Non-Publik)"]
        KMS["Manajemen Kunci Terpisah (NIK_ENCRYPTION_KEY, ARCHIVE_ENCRYPTION_KEY, MFA_ENCRYPTION_KEY)"]
    end

    UI --> Edge
    Edge --> Monolith
    Monolith --> PG
    DOC --> PRIV
    CAS --> PRIV
    ANA --> PRIV
    RET --> PRIV
    PAR -.-> KMS
    RET -.-> KMS
    ACC -.-> KMS
```

---

## 2. Tanggung Jawab Modul & Batas Pemisahan

| Modul | Tanggung Jawab Utama | Model Kunci |
|---|---|---|
| `apps/core` | Urutan ID atomik (`IdSequence`), middleware CSP + MFA enforcement, utilitas keamanan terpusat (`security.py`), endpoint `/healthz/`. | `IdSequence` |
| `apps/accounts` | Autentikasi email, pendaftaran mandiri non-Admin, persetujuan Admin, RBAC 4 peran, TOTP MFA RFC 6238 terenkripsi AES-256-GCM + recovery codes. | `User`, `MFADevice`, `MFARecoveryCode` |
| `apps/schools` | Master sekolah, normalisasi alias, penugasan Guru (`SchoolMembership`), selektor isolasi sekolah. | `School`, `SchoolAlias`, `SchoolMembership` |
| `apps/participants` | Identitas peserta (`sijara_id`), enkripsi NIK AES-256-GCM + HMAC-SHA256 peppered hash, riwayat kelas/sekolah, periode, target agregat/individual, catatan skrining mentah Q1–Q11. | `Participant`, `Enrollment`, `ParticipantChangeLog`, `ReportingPeriod`, `TargetSet`, `TargetMember`, `ScreeningRecord` |
| `apps/imports` | Impor multi-sheet Excel/CSV, validasi magic-byte & anti-ZIP-bomb, pemetaan kolom fuzzy, deteksi duplikasi 4-tier, rollback berbasis efek DB. | `ImportMappingTemplate`, `ImportBatch`, `ImportRow`, `ImportBatchEffect` |
| `apps/screening` | Definisi instrumen modular (MMYS 10–18; extensible ke PHQ-4, SRQ-20, EPDS), versi algoritma *immutable*, lifecycle 5 tahap, hasil skoring & indikator risiko Q7–Q11. | `Instrument`, `AlgorithmVersion`, `ScreeningResult`, `RiskIndicator`, `ScoringExecution` |
| `apps/cases` | Registrasi kasus tindak lanjut, alur status & *reopen*, penugasan staf, rujukan fasilitas, ekspor standar vs sensitif. | `FollowUpCase`, `CaseStatusTransition`, `CaseAssignmentHistory`, `ReferralRecord` |
| `apps/documentation` | Catatan tindak lanjut (`HEALTHCARE_ONLY` vs `AUTHORIZED_SCHOOL_VIEW`), lampiran privat (validasi Pillow/pypdf), salinan PDF/gambar tersanitasi khusus sekolah. | `FollowUpRecord`, `CaseDocument` |
| `apps/notifications` | Pengingat & notifikasi operasional internal tanpa konten klinis sensitif. | `Notification` |
| `apps/analytics` | Agregasi ORM untuk cakupan (3 mode denominator), analitik lintas instrumen, proteksi `n < 5` + *complementary suppression* backend, Custom Report Builder, `ReportRun` *immutable*. | `ReportTemplate`, `ReportRun` |
| `apps/retention` | Evaluasi retensi 2 tahun kalender, `LegalHold`, ekspor SHA-256, arsip kasus *unresolved* terenkripsi AES-256-GCM (`SIJARA_ARC_V1`), purge 2 lapis, restorasi terkendali, `DeletionManifest`. | `RetentionPolicy`, `LegalHold`, `RetentionBatch`, `RetentionExport`, `ArchiveRecord`, `LifecycleEvent`, `DeletionManifest` |
| `apps/audit` & `apps/lifecycle` | Pencatatan audit *append-only* untuk seluruh aksi autentikasi, MFA, klinis, ekspor, arsip, dan retensi. | `AuditEvent` (`AuditLog`) |

---

## 3. Verifikasi Invarian Arsitektur & Basis Data

1. **Basis Data Terpusat Tunggal:** Seluruh 11 modul berbagi satu skema relasional terpusat dengan integritas *foreign key* (`PROTECT` untuk entitas historis/klinis, `CASCADE` untuk detail turunan).
2. **Pemisahan Kunci Kriptografi 3-Domain:** `NIK_ENCRYPTION_KEY`, `ARCHIVE_ENCRYPTION_KEY`, dan `MFA_ENCRYPTION_KEY` divalidasi secara ketat harus berbeda pada `staging` dan `production`.
3. **Ekstensibilitas Instrumen:** `Instrument` dan `AlgorithmVersion` terpisah dari `ScreeningRecord`; penambahan PHQ-4, SRQ-20, atau EPDS cukup menambah definisi instrumen dan versi algoritma baru tanpa mengubah skema skrining inti.
4. **Zero Migration Drift:** `python manage.py makemigrations --check --dry-run` menghasilkan `No changes detected`.
