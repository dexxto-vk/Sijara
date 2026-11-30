# SIJARA — Arsitektur Sistem, Relasi Database & Rencana S1–S7

**Sistem:** SIJARA (Sistem Informasi Kesehatan Jiwa) — Puskesmas Kecamatan Cilandak  
**Arsitektur:** Django Modular Monolith + PostgreSQL (`pg_trgm`) + HTMX / Bootstrap 5  
**Status:** Tahap S1 (Foundation & Authentication) — data 100% sintetis, belum untuk data pasien nyata.

---

## 1. Resolusi Konflik & Klarifikasi dari Dokumen Referensi

| Temuan / Potensi Konflik | Keputusan yang Dikunci |
| --- | --- |
| Perbedaan redaksi interpretasi MMYS antara Master Plan (*Tidak terindikasi / Ringan / Berat*), Technical Plan (*Kemungkinan gejala ringan / berat*), dan BNBA (`Normal` / `Ringan` / `Berat`). | Simpan kode kanonik (`NORMAL`, `RINGAN`, `BERAT`, `INCOMPLETE`) terpisah untuk **Ansietas** dan **Depresi**. Tampilkan ringkas (`Normal / Ringan / Berat`) di UI, tampilkan redaksi aman klinis (*Kemungkinan gejala ringan/berat*) di detail/laporan, dan petakan otomatis ke `Normal / Ringan / Berat` + bulan kapital saat Export BNBA. |
| Berkas `skrining mmys.xlsx` tidak memiliki baris header, NIK sering diisi `-`, nama sekolah bervariasi ejaan, dan DOB kadang tertukar tanggal skrining (usia `0`). | Import Engine (S2) mendukung file tanpa header, normalisasi `-` → `NULL`, tabel `SchoolAlias` untuk menyatukan ejaan sekolah, serta *fallback* rentang usia BNBA (`7-14` SD/SMP, `15-18` SMA/SMK/MA) bertanda estimasi jika usia `0`/kosong. |
| Kolom persetujuan (`informed consent`) di spreadsheet MMYS belum tercantum di skema awal. | Ditambahkan field boolean sederhana `consent_given` pada entitas `Screening` (S2/S3). |
| Workbook `BNBA PER NOVEMBER.xlsx` berisi 13 sheet (termasuk ~112 ribu baris PHQ) dan *Data Validation* bisa hilang jika ditulis ulang langsung dengan `openpyxl`. | Export BNBA (S5) menghasilkan format siap tempel 31 kolom (`A–AE`) identik dengan sheet `Skrining MMYS` (dan siap modular untuk PHQ-4, SRQ-20, EPDS) tanpa menimpa workbook master Sudin. |
| Isolasi akses Guru saat siswa pindah sekolah sementara kasus masih *monitoring*. | Query `visible_screenings` dan `case_events` mengikat visibilitas Guru ke `screening.school_id` (`shared_school_id`), sehingga riwayat sekolah lama tidak otomatis terbuka untuk sekolah baru. |
| Retensi 2 tahun kalender pada pengingat H-30 di Desember. | Cutoff dihitung berdasarkan parameter eksplisit `rollover_year` (`date(rollover_year - 1, 1, 1)`), bukan sekadar `today.year - 1`. |

---

## 2. Arsitektur Modular Monolith (`sijara/`)

```text
sijara/
├── manage.py
├── config/
│   ├── settings/{base,local,test,production}.py
│   ├── urls.py
│   └── wsgi.py
├── apps/
│   ├── accounts/      # [S1] Custom UUID User, registrasi, approval Admin, RBAC backend
│   ├── schools/       # [S1] Master sekolah, SchoolAlias, SchoolMembership (multi-guru)
│   ├── lifecycle/     # [S1] AuditEvent append-only; [S6] backup, job queue, archive manifests
│   ├── participants/  # [S2] Identitas fleksibel (ID SIJARA, NIK terenkripsi + nik_hash, enrollment)
│   ├── imports/       # [S2] Staging, header/column mapping, NEEDS_REVIEW, batch rollback
│   ├── screening/     # [S3] Registry instrumen (MMYS, PHQ-4, SRQ-20, EPDS), versioning, flags
│   ├── cases/         # [S4] Case tracking, timeline event append-only, rujukan, dokumentasi
│   ├── analytics/     # [S5] Query indikator tunggal, cakupan unik, Data Explorer
│   └── reports/       # [S5] Export CSV/XLSX/PDF agregat & BNBA-compatible
├── templates/         # Bahasa Indonesia, Bootstrap 5 + HTMX, Portal Puskesmas & Portal Guru
├── static/            # CSS klinis teal/putih + 3 logo resmi (PKM Cilandak, Kemenkes, Trisakti)
├── deploy/            # Dockerfile, docker-compose.yml (PostgreSQL 16)
└── docs/              # Dokumentasi arsitektur, ERD, dan changelog
```

---

## 3. Relasi Database Inti (S1 Aktif & Kontrak S2–S6)

### Aktif di S1
- **`accounts.User`** (`id` UUID PK, `email` UQ, `full_name`, `role` [`ADMIN`, `PJ_KESWA`, `NAKES`, `GURU`], `approval_status` [`PENDING`, `APPROVED`, `REJECTED`], `requested_unit`, `is_active`, `verified_by` FK→User, `verified_at`).
- **`schools.School`** (`id` UUID PK, `npsn` nullable UQ, `name`, `level` [`SD`, `SMP`, `SMA`, `SMK`, `MA`], `address`, `kelurahan`, `pic_name`, `active`).
- **`schools.SchoolAlias`** (`id` UUID PK, `school` FK→School, `alias_name`, `normalized_alias` UQ) — menyatukan variasi ejaan saat import.
- **`schools.SchoolMembership`** (`id` UUID PK, `user` FK→User, `school` FK→School, `active_from`, `active_to`, `assigned_by` FK→User) — mendukung banyak akun Guru dalam satu sekolah dengan riwayat penugasan.
- **`lifecycle.AuditEvent`** (`id` UUID PK, `actor` FK→User nullable, `action`, `object_type`, `object_id`, `metadata` JSON, `created_at`) — append-only, tanpa kata sandi atau narasi klinis sensitif.

### Kontrak Relasi Tahap Lanjutan (S2–S6)
- `School` → `TargetSet` (per periode & instrumen) → `TargetMember` → `Participant` (`sijara_id` UQ, `nik_encrypted`, `nik_hash` nullable UQ, `domisili_text`, `Enrollment` historis).
- `Participant` → `Screening` (`school` FK historis, `instrument_version` FK, `consent_given`, `age_range_bnba`, `age_estimated`) → `ScreeningResponse` / `ScreeningResult` / `RiskFlag`.
- `Screening` → `Case` → `CaseEvent` (append-only, `visibility` + `shared_school_id`) → `Attachment` (private storage via `X-Accel-Redirect`).

---

## 4. Checklist & Kriteria Penerimaan S1–S7

| Tahap | Ruang Lingkup | Kriteria Penerimaan Utama |
| --- | --- | --- |
| **S1 — Foundation & Auth** | Repo modular monolith, Custom UUID User, registrasi mandiri (tanpa Admin), approval Admin, School + Alias + Membership, RBAC backend/query-level, UI responsif + 3 logo resmi, AuditEvent, `seed_demo`, tests. | Akun `PENDING`/`REJECTED` ditolak login; `ADMIN` tidak bisa didaftarkan publik; Guru terkunci pada 4 menu *read-only* & sekolah sendiri di backend; Nakes/PJ tidak bisa approve Admin/eskalasi peran; seluruh tes lulus. |
| **S2 — Database & Data Processing** | Master sasaran (agregat & individu), identitas fleksibel, input manual, Import Engine + mapping + `NEEDS_REVIEW` + batch rollback aman, search `pg_trgm`. | Import file tanpa header & NIK `-` berhasil; duplikat identik ditahan; rollback memblokir penghapusan jika ada tindak lanjut. |
| **S3 — Clinical Scoring Engine** | Registry instrumen berversi (MMYS 10–18 aktif; fondasi PHQ-4, SRQ-20, EPDS), 8 pola Ansietas/Depresi + flag Q7–Q11, kontrol khusus Admin. | 100% kombinasi MMYS + kosong lulus unit test; non-Admin ditolak mengubah algoritma. |
| **S4 — Case Tracking & Docs** | Timeline kasus append-only, status rujukan/evaluasi, upload foto/PDF privat (`X-Accel-Redirect`), kontrol visibilitas ke Guru. | Lampiran internal tidak bisa diakses Guru lewat URL langsung (anti-IDOR). |
| **S5 — Analytics & Reporting** | Definisi indikator tunggal, Data Explorer, export CSV/XLSX/PDF agregat & BNBA siap tempel 31 kolom, audit export. | Angka dashboard, drill-down, dan export 100% konsisten; label BNBA tervalidasi. |
| **S6 — Lifecycle, Security & Archive** | Retensi 2 tahun kalender (`rollover_year`), arsip terenkripsi + verifikasi checksum/restore, pengingat H-30/H-7/H-1, rate limiting. | Simulasi 2026→2027 memblokir purge jika verifikasi arsip gagal. |
| **S7 — Integration & Deployment** | Uji beban sintetis, uji keamanan OWASP, UAT HP/desktop, runbook, serah terima. | Seluruh acceptance suite lulus & dokumentasi serah terima lengkap. |
