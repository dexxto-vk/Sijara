# Laporan Audit Keamanan, RBAC, MFA & Dependensi — SIJARA v0.8.0

**Tanggal Audit:** 30 November 2026  
**Target:** SIJARA `v0.8.0` (Stage S1–S7)

---

## 1. Ringkasan Eksekutif Audit Keamanan (OWASP & Tata Kelola Klinis)

Seluruh kontrol keamanan aplikasi, perlindungan data sensitif, autentikasi dua faktor (*privileged MFA*), dan isolasi peran telah diaudit dan diuji secara otomatis pada `tests/test_p07_s7_security_mfa_e2e.py` serta suite regresi S1–S6.

| Area Audit | Kontrol yang Diverifikasi | Status |
|---|---|---|
| **Autentikasi & Sesi** | Argon2 password hashing, persetujuan Admin wajib (blokir pendaftaran `ADMIN`), login throttling 5 percobaan (HTTP 429) berbasis `DatabaseCache` bersama di staging/production, `SESSION_COOKIE_HTTPONLY`, `SESSION_EXPIRE_AT_BROWSER_CLOSE=True`, sesi 8 jam, proteksi non-enumerasi reset sandi. | **LULUS** |
| **Privileged TOTP MFA** | RFC 6238 (`pyotp==2.9.0`) untuk `ADMIN` & `PJ_KESWA`, flag `REQUIRE_PRIVILEGED_MFA` (`False` di local/simulation, `True` di staging/production), rahasia TOTP terenkripsi AES-256-GCM (`MFA_ENCRYPTION_KEY` terpisah + rotasi kunci), 8 kode pemulihan *single-use* ter-hash, anti-replay timestep, rate-limit HTTP 429, middleware penegakan tanpa celah bypass endpoint, zero secret logging. | **LULUS** |
| **CSP & Header HTTP** | `Content-Security-Policy` ketat berbasis per-request cryptographic nonce (`default-src 'self'; script-src 'self' 'nonce-...'; object-src 'none'; frame-ancestors 'none'`), **nol tautan CDN eksternal** (Bootstrap 5.3.3, HTMX 2.0.4, Chart.js 4.4.7 seluruhnya lokal), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, HSTS di staging/production. | **LULUS** |
| **Upload, Path & Redirect** | Validasi magic-byte & struktur biner (Pillow/pypdf untuk lampiran; magic-byte & anti-ZIP-bomb untuk CSV/XLSX), `resolve_safe_private_path()` memblokir *path traversal* (`../` & null-byte), `validate_safe_redirect_url()` memblokir *open redirect* (`https://evil.example`, `//evil.example`). | **LULUS** |
| **Proteksi Data Klinis** | Q7–Q11 tidak pernah terekspos ke `GURU`, isolasi sekolah di backend selector, `n < 5` + *complementary suppression* di backend, catatan klinis `HEALTHCARE_ONLY`, dokumen sekolah berupa salinan tersanitasi terpisah, ekspor sensitif wajib justifikasi + `AuditLog`, `production_purge_approved=False` default, MMYS tetap `ACTIVE_SIMULATION`. | **LULUS** |
| **Django Deploy Check** | `DJANGO_SETTINGS_MODULE=config.settings.production python manage.py check --deploy --fail-level WARNING` → `System check identified no issues (0 silenced).` | **LULUS** |

---

## 2. Verifikasi Matriks RBAC 4 Peran

| Kemampuan / Endpoint | ADMIN | PJ_KESWA | NAKES | GURU |
|---|---|---|---|---|
| Persetujuan akun & reset MFA pengguna lain | Ya | Tidak (403) | Tidak (403) | Tidak (403) |
| Master Sekolah, Peserta, Impor Massal & Skrining Manual | Ya | Ya | Ya | Tidak (403) |
| Review & Sign-off Klinis Algoritma MMYS | Tidak (dipisah) | **Ya (Sign-off)** | Tidak (403) | Tidak (403) |
| Aktivasi Produksi Algoritma (pasca sign-off PJ Keswa) | **Ya (Aktivasi)** | Tidak (dipisah) | Tidak (403) | Tidak (403) |
| Manajemen Kasus, Rujukan & Dokumentasi Klinis | Ya | Ya | Ya | Tidak (403) |
| Ekspor Sensitif (NIK / Q7–Q11 / Narasi Klinis) | Ya (berjustifikasi) | Ya (berjustifikasi) | Tidak (403) | Tidak (403) |
| Portal Guru (`/guru/*`, `n < 5` suppression, sekolah sendiri) | — | — | — | **Ya (Read-only)** |
| Modul Retensi & Arsip (`/retensi/*`) | Penuh (Purge 2-lapis) | Kelola & Restorasi Arsip | Baca saja | **Blokir (403)** |
| Wajib TOTP MFA saat `REQUIRE_PRIVILEGED_MFA=True` | **Wajib** | **Wajib** | Tidak | Tidak |

---

## 3. Hasil Analisis Statis & Audit Dependensi

| Alat | Perintah | Hasil Aktual di Sandbox (30 Nov 2026) |
|---|---|---|
| **Ruff** (`0.17.6`) | `ruff check apps config tests` | **`All checks passed!` (0 error)** |
| **Bandit** (`1.9.4`) | `bandit -r apps config -ll -x "*/migrations/*"` | **0 temuan Medium / High** |
| **Django Deploy Check** | `manage.py check --deploy --fail-level WARNING` | **`0 issues (0 silenced)`** |
| **Migration Drift** | `manage.py makemigrations --check --dry-run` | **`No changes detected`** |
| **pip-audit** (`2.10.1`) | `pip-audit -r requirements.txt` | **Terblokir di kontainer sandbox** oleh sertifikat SSL proxy self-signed (`CERTIFICATE_VERIFY_FAILED` ke `pypi.org`). Langkah `pip-audit -r requirements.txt` telah dipasang wajib pada `.github/workflows/ci.yml` agar berjalan penuh di GitHub Actions dan mesin lokal. |

---

## 4. Prosedur Pemulihan Akun Privileged MFA

1. **Pemulihan Mandiri:** Gunakan salah satu dari 8 kode pemulihan sekali pakai (`XXXX-XXXX-XXXX`) yang dicetak saat pendaftaran MFA. Setiap pemakaian dicatat di `AuditLog` (`mfa.recovery_code_used`) tanpa menyimpan nilai kode.
2. **Pemulihan Administratif Terkendali:** Jika perangkat dan seluruh kode pemulihan hilang, **Administrator lain** (bukan akun sendiri) melakukan reset via `admin_reset_user_mfa()` (`/mfa/reset/<user_id>/`) dengan **justifikasi tertulis minimal 10 karakter** setelah verifikasi identitas luring. Pengguna wajib mendaftar ulang MFA pada login berikutnya.
