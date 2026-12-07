# Changelog SIJARA

## [0.2.0-p01] — 2026-11-30 (Penyelarasan P01 Stage S1 + Fondasi S2)
### Ditambahkan
- Struktur batas 14 modul Django (`core`, `accounts`, `schools`, `participants`, `targets`, `screening`, `imports`, `cases`, `documentation`, `analytics`, `reports`, `notifications`, `audit`, `archives`).
- 7 halaman otentikasi lengkap: Masuk, Registrasi dinamis (Guru vs Nakes/PJ), Lupa Kata Sandi (non-enumerasi), Reset Kata Sandi, Menunggu Persetujuan Admin, Profil Pengguna, dan Akses Ditolak (403).
- Login throttling berbasis cache (maks 5 percobaan gagal per 10 menit → HTTP 429).
- Approval Center Admin lengkap: pencarian, filter peran/status, tombol Setujui, Tolak, dan Nonaktifkan (anti *self-approval* & anti *self-deactivation*).
- Dashboard terpisah untuk Nakes/PJ dan Guru dengan angka aktual database dan status jujur untuk metrik S3–S5.
- Command opsional `seed_s1_demo` (diblokir di `DEBUG=False`, default database tetap kosong bersih).
- Suite pengujian penerimaan P01 (`tests/test_p01_s1_acceptance.py`).

## [0.1.0-s1-s2] — 2026-11-30
- Fondasi S1 (Custom UUID User, School + Alias + Membership, RBAC backend/query-level, 3 logo resmi).
- Fondasi S2 (`apps/participants` dengan kelas angka `1–12` tanpa sub-kelas & enkripsi NIK + `nik_hash`; `apps/imports` dengan Excel tanpa/dengan header, `NEEDS_REVIEW`, dan rollback aman).
