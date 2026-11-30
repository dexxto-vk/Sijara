# Changelog — SIJARA

Seluruh perubahan bermakna pada repositori SIJARA dicatat secara kronologis pada dokumen ini.

---

## [0.5.0] — Tahap S4 (Case Tracking & Documentation Management — P04) — 2026-11-30

### Added
- **Modul `apps/cases` (Manajemen Kasus, Alur Status, Penugasan & Rujukan):**
  - Model `FollowUpCase` (`CASE-00001`), `CaseStatusTransition`, `CaseAssignmentHistory`, dan `ReferralRecord` (`REF-00001`) terhubung langsung ke `Participant`, `School`, `ScreeningRecord`, `ScreeningResult`, `RiskIndicator`, dan `ReportingPeriod`.
  - Tombol **"Buka Kasus Tindak Lanjut"** pada `/skrining/hasil/` yang membuka 1 kasus primer (`PENDING_REVIEW`, prioritas `"Menunggu Penilaian Prioritas Staf"`), menautkan seluruh indikator `Q7–Q11` beserta snapshot status *positive/negative/missing/invalid* yang terjaga historis meskipun hasil skrining direkalkulasi, memasang penanda internal asesmen keselamatan (`safety_assessment_flag`) untuk `Q8–Q10` tanpa diagnosis otomatis atau tenggat fiktif, serta mencegah duplikasi kasus tak sengaja (episode tambahan hanya lewat alur eksplisit beraudit).
  - *State machine* terkontrol 10 status (`NEW` hingga `COMPLETED`/`CLOSED`/`CANCELLED`): penutupan (`COMPLETED`/`CLOSED`) wajib memiliki minimal 1 `FollowUpRecord` + `closure_reason`; pembukaan kembali (`REOPEN`) memerlukan alasan wajib, mencatat timeline/audit permanen, dibatasi sesuai peran (`ADMIN`/`PJ_KESWA` semua kasus, `NAKES` kasus penugasan/ruang lingkupnya, `GURU` diblokir), dan **otomatis mengirim notifikasi ke `PJ_KESWA` saat `NAKES` membuka kembali kasus tertutup**.
  - Pelacakan rujukan penuh (8 status, pembedaan inisiasi rujukan, kontak keluarga, penerimaan fasilitas tujuan, dan dokumentasi hasil tindak lanjut sebelum `COMPLETED`).
  - **Export Kasus Terkontrol (`/kasus/export/`):** Mendukung `CSV` dan `XLSX`, pilihan kolom, filter tanggal/sekolah/status/staf, proteksi injeksi formula, dan log audit lengkap. `NAKES` hanya dapat mengekspor kolom operasional standar (tanpa NIK, detail `Q7–Q11`, dan narasi klinis); `ADMIN` & `PJ_KESWA` dapat mengaktifkan kolom sensitif dengan justifikasi tertulis wajib dan dekripsi NIK eksplisit melalui penyimpanan privat sementara; `GURU` diblokir (`HTTP 403`).
- **Modul `apps/documentation` (Dokumentasi Tindak Lanjut & Lampiran Privat):**
  - Model `FollowUpRecord` (`FU-00001`, 10 jenis kegiatan) dan `CaseDocument` (`DOC-00001`) disimpan eksklusif di `PRIVATE_STORAGE_ROOT` (di luar `static/`).
  - Validasi ketat lampiran: `JPG`/`PNG`/`WEBP` maks 5 MB (magic bytes + **Pillow**) dan `PDF` maks 10 MB (magic bytes + **`pypdf`**); berkas eksekutabel/disamarkan/rusak ditolak; penggantian dokumen mempertahankan versi sebelumnya (`is_current=False`).
  - **Pemisahan Ketat Visibilitas Sekolah:** Semua dokumen unggahan default `HEALTHCARE_ONLY` dan dokumen klinis asli dilarang keras dibuka langsung ke sekolah. Otorisasi `AUTHORIZED_SCHOOL_VIEW` (oleh `ADMIN`, `PJ_KESWA`, atau `NAKES` penanggung jawab dengan alasan wajib & audit) menerbitkan **salinan tersanitasi terpisah** (`is_sanitized_school_copy=True`) yang diunduh lewat endpoint terotorisasi `/dokumen/<id>/unduh/` dan tampil di menu **Dokumentasi** Portal Guru khusus sekolah penugasan.
- **Modul `apps/notifications` (Pusat Notifikasi Internal):**
  - Model `Notification` dan halaman `/notifikasi/` dengan pratinjau non-klinis, badge belum dibaca di navbar, tandai dibaca, serta sinkronisasi pengingat tindak lanjut jatuh tempo/mendekat.
- **11 Halaman UI Bahasa Indonesia Responsif** + integrasi Dashboard Puskesmas & Portal Guru + 4 *screenshot* halaman implementasi (`docs/screenshots_s4/`).
- Suite uji otomatis `tests/test_p04_s4_cases.py` (total **55/55 `pytest` lulus** termasuk seluruh regresi S1–S3).

### Database & Dependencies
- Migrasi baru: `notifications.0001_initial`, `cases.0001_initial`, `documentation.0001_initial`.
- Dependensi baru di `requirements.txt`: `pypdf>=4.0`.

---

## [0.4.0] — Tahap S3 (Clinical Scoring Engine MMYS 10–18 Tahun — P03) — 2026-11-30
- Modul `apps/screening`, 8+8 pola MMYS, indikator risiko independen `Q7–Q11`, lifecycle algoritma 5 tahap + immutability, banner simulasi, dan isolasi ketat Portal Guru (**51/51 `pytest` lulus**).

## [0.3.1] — Tahap S2.1 (Audit Keamanan, Verifikasi & Hardening P02.1) — 2026-11-30
- Enkripsi NIK AES-256-GCM berversi + rotasi kunci, `ImportBatchEffect` rollback atomik, `IdSequence`, import `SCHOOLS`/`INDIVIDUAL_TARGETS`, `consent_status` eksplisit, dan `pg_trgm` (**29/29 `pytest` lulus**).

## [0.3.0] — Tahap S2 (Database & Data Processing Engine — P02) — 2026-11-30
- `ScreeningRecord`, `ParticipantChangeLog`, `ReportingPeriod`, deteksi multi-sheet, mapping kolom, format tanggal `dd/mm/yyyy`.

## [0.2.0] — Tahap S1 (Foundation & Authentication — P01) — 2026-11-30
- Arsitektur 14 modul Django, 7 halaman otentikasi, login throttling, Admin Approval Center, RBAC, dan `seed_s1_demo` (opt-in `DEBUG=True`).
