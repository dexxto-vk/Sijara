# Laporan Penyelesaian Pengembangan — SIJARA Stage S1

**Tahap:** S1 — Foundation & Authentication (Penyelarasan P01)  
**Versi:** `0.2.0`  
**Tanggal:** 30 November 2026  
**Status Keseluruhan:** `READY FOR REVIEW` (siap direview & diuji lokal oleh pemilik proyek; belum untuk produksi)

---

## A. Ringkasan Eksekutif
Tahap S1 membangun fondasi modular monolith Django 5.2 LTS untuk SIJARA dengan arsitektur batas 14 modul, otentikasi berbasis database (7 halaman lengkap), persetujuan akun oleh Administrator, kontrol akses berbasis peran (RBAC) di level backend dan query database, isolasi ketat Portal Guru (4 menu *read-only* khusus sekolah sendiri), serta log audit *append-only*. Seluruh 16 pengujian otomatis lulus pada lingkungan lokal SQLite.

## B. Matriks Implementasi Fitur

| Fitur | Fungsi yang Diharapkan | Implementasi Aktual | Status | Catatan |
| --- | --- | --- | --- | --- |
| Arsitektur 14 Modul | Batas modul `core` s.d. `archives` dalam 1 repo Django | Seluruh 14 direktori modul dibuat di `apps/`; modul S1 aktif | COMPLETED | Modul S3–S6 sengaja belum diisi fitur palsu |
| Branding & Desain Sistem | Putih/teal/mint, Bahasa Indonesia, 3 logo asli | `DESIGN.md`, `sijara.css`, `base.html`, 3 PNG logo asli di `static/img/` | COMPLETED | Kontras terverifikasi WCAG AA |
| 7 Halaman Otentikasi | Login, Daftar, Lupa/Reset Sandi, Pending, Profil, 403 | Seluruh 7 halaman & URL aktif di `apps/accounts` | COMPLETED | Reset sandi lokal via `console.EmailBackend` |
| Login Throttling | Batasi percobaan gagal | Cache-backed throttling (5 gagal/10 menit → HTTP 429) | PARTIALLY COMPLETED | Memakai `LocMemCache`; produksi wajib Redis/DB cache |
| Registrasi Mandiri | Nakes, PJ Keswa, Guru; tanpa Admin; toggle sekolah/institusi | `PublicRegistrationForm` + JS toggle + blokir `ADMIN` di form & service | COMPLETED | Teruji di `test_p01_s1_acceptance.py` |
| Approval Center Admin | Cari, filter peran/status, Setujui/Tolak/Nonaktifkan | `/admin/persetujuan/` + anti-*self-approval* & anti-*self-deactivation* | COMPLETED | Hanya dapat diakses peran `ADMIN` |
| RBAC & Isolasi Portal Guru | 4 menu *read-only*, blokir lintas sekolah & direct URL | `require_roles(..., read_only=True)` + `visible_schools(user)` | COMPLETED | Teruji HTTP 403/405 pada URL langsung |
| Model Database S1 | `User`, `School`, `SchoolAlias`, `SchoolMembership`, `Participant`, `Enrollment`, `AuditEvent` | Seluruh model & 9 file migrasi diterapkan bersih | COMPLETED | NIK opsional, terenkripsi + `nik_hash` |
| Dashboard Nakes & Guru | Angka aktual DB; status jujur untuk fitur S3–S5 | Terpisah di `/dashboard/` & `/guru/dashboard/` | COMPLETED | Nol angka fiktif pada metrik S3–S5 |
| Seed Data Sintetis Opsional | 1 Admin, 2 Nakes, 1 PJ, multi Guru, 5 sekolah, >=30 peserta | `manage.py seed_s1_demo` (32 peserta, diblokir saat `DEBUG=False`) | COMPLETED | Default database tetap mulai bersih |
| Uji Responsif Browser Nyata | Verifikasi visual desktop/tablet/HP di browser | Layout Bootstrap 5 responsif di kode; belum ada uji Playwright/browser E2E | PARTIALLY COMPLETED | Perlu verifikasi manual/UAT di browser |

## C. Perubahan Kode Sumber
- **Modul Baru / Diperluas:** `apps/core/` (`context_processors.py`), `apps/audit/` (`services.py`), `apps/accounts/` (`models.py`, `services.py`, `forms.py`, `views.py`, `permissions.py`, `urls.py`, `management/commands/seed_s1_demo.py`), `apps/schools/` (`models.py`, `selectors.py`, `forms.py`, `views.py`), `apps/lifecycle/` (`models.py`, `services.py`), serta fondasi awal S2 di `apps/participants/` dan `apps/imports/`.
- **Template Baru / Diperbarui:** `templates/base.html`, `templates/accounts/{login,register,pending,profile,password_reset_form,password_reset_done,password_reset_confirm,password_reset_complete}.html`, `templates/errors/403.html`, `templates/portal_puskesmas/{dashboard,admin_approvals,schools,audit}.html`, `templates/portal_guru/module.html`.
- **File Dihapus:** `apps/accounts/management/commands/seed_demo.py` (diganti `seed_s1_demo.py` yang bersifat opt-in lokal agar web asli mulai bersih).

## D. Perubahan Database
Rincian lengkap tersedia di `docs/DATABASE_SCHEMA.md`. Total **9 file migrasi** (`accounts` 0001–0002, `schools` 0001–0002, `participants` 0001–0002, `imports` 0001–0002, `lifecycle` 0001) berhasil dijalankan tanpa error pada SQLite lokal.

## E. Perubahan Backend & Endpoint
Rincian lengkap seluruh rute HTTP, metode, dan kewenangan peran tersedia di `docs/API_REFERENCE.md`.

## F. Perubahan Frontend & UI
- Seluruh antarmuka menggunakan Bahasa Indonesia, palet putih/teal/mint, dan 3 logo resmi di header.
- Shell terotentikasi memuat pencarian global (khusus staf Puskesmas), lencana periode pelaporan, notifikasi permintaan pending (khusus Admin), link Profil Pengguna, dan tombol Keluar (POST + CSRF).
- *Catatan tangkapan layar:* Pratinjau halaman Django tidak dirender melalui browser headless pada VM ini; verifikasi visual dapat dilakukan langsung pada `http://127.0.0.1:8000` saat menjalankan server lokal.

## G. Tinjauan Keamanan
- **Password & Sesi:** Argon2 (`Argon2PasswordHasher`), `SESSION_COOKIE_HTTPONLY = True`, `SameSite = Lax`, `X_FRAME_OPTIONS = DENY`, `SECURE_CONTENT_TYPE_NOSNIFF = True`, dan pengaturan HSTS/HTTPS di `production.py`.
- **RBAC & Anti-IDOR:** Ditegakkan di decorator server (`require_roles`) dan query selector (`visible_schools`, `authorized_school_ids`). Guru mendapat `403` pada seluruh rute Puskesmas/Admin dan `405` pada `POST` ke rute Guru.
- **Risiko Tersisa (lihat `docs/KNOWN_ISSUES.md`):** `LocMemCache` untuk login throttling tidak terbagi antar proses worker di produksi; belum ada MFA untuk Admin (dijadwalkan S6); enkripsi NIK saat ini bergantung pada `SECRET_KEY` (perlu kunci terpisah khusus enkripsi field sebelum produksi).

## H. Checklist Penerimaan S1 (P01)

| Persyaratan P01 | Implementasi | Bukti Uji | Status Akhir |
| --- | --- | --- | --- |
| Registrasi Nakes, PJ Keswa, Guru & blokir Admin publik | `register_public_user` + `PublicRegistrationForm` | `test_p01_registration_nakes_pj_guru_and_block_admin` | COMPLETED |
| Akun Pending/Ditolak/Nonaktif tidak bisa akses | `LoginForm` + `require_roles` + `deactivate_user` | `test_pending_and_rejected_users_cannot_login`, `test_p01_deactivate...` | COMPLETED |
| Hanya Admin bisa approve; anti-eskalasi Nakes/PJ | `approve_user` + `@require_roles(ADMIN)` | `test_only_admin_can_approve_and_nakes_cannot_escalate` | COMPLETED |
| Multi-guru dalam 1 sekolah & isolasi lintas sekolah | `SchoolMembership` + `visible_schools` | `test_guru_rbac_strict_readonly_and_school_isolation` | COMPLETED |
| Peserta tanpa NIK & alamat tidak lengkap | `Participant` (`nik_hash` nullable, `address_text` bebas) | `test_nik_encryption_and_normalizer`, `test_p01_seed_s1_demo_meets_section10_counts` | COMPLETED |
| Logout membatalkan sesi & throttling login | `logout_view` (POST) + cache throttling | `test_p01_login_throttling...`, `test_p01_deactivate...` | COMPLETED |
| Uji responsif HP/desktop di browser nyata | Template Bootstrap 5 responsif | Belum diuji dengan browser E2E | NEEDS MANUAL UAT |
| Validasi PostgreSQL 16 nyata (`pg_trgm`) | `deploy/docker-compose.yml` siap | Belum dijalankan di daemon Docker VM | NEEDS ENV TEST |

## I. Tinjauan Git & Kontrol Versi
Saat inspeksi pada lingkungan VM, direktori `sijara/` belum diinisialisasi sebagai repositori Git (`fatal: not a git repository`). Tidak ada commit atau push yang dilakukan secara otomatis. Seluruh file siap diinisialisasi di komputer lokal pengguna (`C:\Users\LENOVO\Documents\SIJARA`) dengan `.gitignore` yang memblokir `.env`, `db.sqlite3`, serta berkas `.xlsx`/`.csv` data pasien.
