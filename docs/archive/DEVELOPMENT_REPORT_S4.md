# Laporan Pengembangan SIJARA — Tahap S4 (P04: Case Tracking & Documentation Management)

- **Versi:** `0.5.0`
- **Tanggal:** `30/11/2026`
- **Basis Sebelumnya:** Tahap S3 (`v0.4.0`, 51/51 `pytest` lulus)
- **Lingkup:** Manajemen Kasus Tindak Lanjut (`apps/cases`), Dokumentasi & Lampiran Privat (`apps/documentation`), Pusat Notifikasi Internal (`apps/notifications`), Export Terkontrol CSV/XLSX, 11 Halaman UI Bahasa Indonesia, serta integrasi Dashboard Puskesmas & Portal Guru.

---

## 1. Realisasi 4 Keputusan Mengikat Pemilik Proyek

1. **Otorisasi Export Kasus (`apps/cases/exports.py`, `/kasus/export/`):**
   - `ADMIN` dan `PJ_KESWA` dapat mengekspor dataset standar maupun sensitif (wajib justifikasi tertulis dan dicatat pada `AuditLog`).
   - `NAKES` hanya dapat mengekspor kolom operasional standar (NIK, detail `Q7–Q11`, dan narasi klinis dikecualikan secara default).
   - `GURU` diblokir total (`HTTP 403`).
   - Dekripsi NIK melalui `Participant.get_nik()` hanya dipanggil jika `include_sensitive=True` dan kolom `nik` dipilih secara eksplisit; berkas export sementara diproses di `PRIVATE_STORAGE_ROOT/tmp_exports/` dan langsung dihapus setelah respons dikirim, dengan proteksi injeksi formula (`sanitize_csv_cell`).
2. **Pembukaan Kasus dari `/skrining/hasil/` (`apps/cases/services.py`):**
   - Tombol **"Buka Kasus Tindak Lanjut"** membuat 1 kasus primer (`CASE-00001`) tertaut ke `ScreeningRecord` & `ScreeningResult`, dengan status awal `PENDING_REVIEW` dan prioritas `"Menunggu Penilaian Prioritas Staf"`.
   - Seluruh status `Q7–Q11` (*positive*, *negative*, *missing*, *invalid*) direkam dalam `source_q7_q11_snapshot` beserta versi algoritma & interpretasi historis (tidak tertimpa jika skrining direkalkulasi).
   - `Q8–Q10` mengaktifkan `safety_assessment_flag` internal staf Puskesmas tanpa diagnosis klinis otomatis atau tenggat fiktif. Duplikasi kasus pada skrining yang sama diblokir kecuali melalui alur episode tambahan dengan alasan eksplisit beraudit.
3. **Penutupan & Pembukaan Kembali Kasus (`apps/cases/services.py`):**
   - Penutupan (`COMPLETED`/`CLOSED`) mewajibkan minimal 1 `FollowUpRecord` + `closure_reason`.
   - `REOPEN` memerlukan alasan wajib dan mencatat `CaseStatusTransition(is_reopen=True)` + `AuditLog`: `ADMIN` & `PJ_KESWA` (semua kasus), `NAKES` (kasus penugasan/ruang lingkupnya), `GURU` diblokir. Setiap pembukaan kembali oleh `NAKES` otomatis mengirim notifikasi in-app ke seluruh `PJ_KESWA`.
4. **Lampiran Privat & Salinan Sekolah Tersanitasi (`apps/documentation/services.py`):**
   - Disimpan di `PRIVATE_STORAGE_ROOT` (di luar `static/`), divalidasi dengan magic bytes + **Pillow** (`JPG`/`PNG`/`WEBP` maks 5 MB) dan **`pypdf`** (`PDF` maks 10 MB), serta disajikan hanya lewat `/dokumen/<id>/unduh/`.
   - Seluruh unggahan default `HEALTHCARE_ONLY`; mutasi langsung dokumen klinis asli ke `AUTHORIZED_SCHOOL_VIEW` diblokir di `CaseDocument.save()`.
   - `create_authorized_school_copy` (khusus `ADMIN`, `PJ_KESWA`, atau `NAKES` penanggung jawab kasus, dengan alasan wajib & audit) menerbitkan **salinan tersanitasi terpisah** (`is_sanitized_school_copy=True`) yang hanya dapat diakses Guru dari sekolah terkait pada menu **Dokumentasi** Portal Guru.

---

## 2. Daftar 11 Halaman Fungsional & Bukti Screenshot

1. `/kasus/dashboard/` — Dashboard Manajemen Kasus (`docs/screenshots_s4/01_dashboard_kasus.png`)
2. `/kasus/` — Daftar Kasus & Pembukaan Kasus Manual
3. `/kasus/<id>/` — Detail Kasus, Penilaian Prioritas, Penugasan, Status & Reopen (`docs/screenshots_s4/02_detail_kasus.png`)
4. `/kasus/<id>/timeline/` — Timeline Kasus Terpadu
5. `/kasus/penugasan/` — Manajemen Penugasan & Antrean Belum Ditugaskan
6. `/dokumen/kasus/<id>/tindak-lanjut/` — Dokumentasi Kegiatan Tindak Lanjut
7. `/dokumen/` — Manajemen Dokumen Privat & Penerbitan Salinan Sekolah (`docs/screenshots_s4/03_dokumen_privat.png`)
8. `/kasus/rujukan/` — Pelacakan Rujukan Multi-Tahap
9. `/kasus/cari/` — Pencarian Kasus Lanjutan (Filter Gabungan)
10. `/kasus/export/` — Export Kasus Terkontrol (CSV/XLSX)
11. `/notifikasi/` — Pusat Notifikasi Internal Staf Puskesmas

Integrasi Portal Guru (`/guru/dokumentasi/`): `docs/screenshots_s4/04_portal_guru_dokumentasi.png`.
