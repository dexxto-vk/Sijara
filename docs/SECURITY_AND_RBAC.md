# Arsitektur Keamanan & Matriks RBAC SIJARA (`SECURITY_AND_RBAC.md`)

## 1. Matriks Peran & Hak Akses

| Fitur / Modul | `ADMIN` | `PJ_KESWA` | `NAKES` | `GURU` |
|---|---|---|---|---|
| Manajemen Pengguna & Persetujuan Akun | Penuh | Ditolak (403) | Ditolak (403) | Ditolak (403) |
| Manajemen Algoritma & Aktivasi Produksi | Draft, Validasi, Aktivasi (terpisah dari sign-off) | Sign-Off Klinis saja | Ditolak (403) | Ditolak (403) |
| Peserta, Skrining, Kasus, Tindak Lanjut | Penuh | Penuh | Penuh (sesuai penugasan untuk aksi tertentu) | Ditolak (403) |
| Ekspor Sensitif (NIK / Q7–Q11 / Catatan Klinis) | Ya (justifikasi + audit) | Ya (justifikasi + audit) | Ditolak (403) | Ditolak (403) |
| Unduh Paket Arsip Kasus Klinis (`/retensi/arsip/<id>/unduh/`) | Ya (POST + justifikasi + audit) | Ya (POST + justifikasi + audit) | **Ditolak (403)** (baca metadata saja) | Ditolak (403) |
| Portal Sekolah & Proteksi `n < 5` | Tidak relevan | Tidak relevan | Tidak relevan | Baca-saja sekolah sendiri; `/guru/indikator-risiko/` hanya menampilkan `SchoolCopy` terotorisasi |
| Diagnostik `/healthz/ready/` | Ya (atau `X-Sijara-Health-Token`) | Ditolak (403) | Ditolak (403) | Ditolak (403) |

## 2. Pengendalian Keamanan Aplikasi (OWASP)

- **MFA Privileged (`ADMIN` & `PJ_KESWA`):** TOTP RFC 6238 terenkripsi AES-256-GCM (`SIJARA_MFA_V1`), anti-replay `last_used_timestep` terkunci baris, 8 kode pemulihan *hashed* sekali pakai, *rate-limit* per akun lintas IP di `DatabaseCache`, dan pencabutan sesi instan per pengguna via `session_version`.
- **Header & Cache:** CSP berbasis *per-request nonce* tanpa CDN eksternal, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, HSTS 1 tahun + preload di staging/production, serta `Cache-Control: no-store, private` pada seluruh respons terautentikasi.
- **Integritas Log Audit (`AuditEvent`):** Bersifat *append-only* di level ORM & Django Admin (menolak `UPDATE` dan `DELETE`), tanpa menyimpan kata sandi, token, NIK mentah, atau narasi klinis.
- **Immutabilitas Kasus Terarsip:** Kasus berstatus `is_archived=True` menolak seluruh mutasi (status, prioritas, penugasan, rujukan, tindak lanjut, unggah/ganti dokumen, dan `SchoolCopy`) hingga direstorasi secara resmi melalui `restore_archived_case()`.
- **Proteksi Upload & Ekspor:** Validasi *magic bytes* + struktur Pillow/pypdf, anti-ZIP-bomb & anti-ZIP-slip, sanitasi formula CSV/XLSX (`=`, `+`, `-`, `@`), dan enkripsi AES-256-GCM `SIJARA_DOC_V1` di disk dengan proteksi anti-downgrade plaintext.
