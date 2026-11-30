# Referensi Rute & Endpoint Aktual SIJARA (`API_REFERENCE.md`)

**Status:** Hanya mendokumentasikan rute yang benar-benar terpasang di `config/urls.py` pada versi `0.2.0`.

| URL | Metode | Autentikasi | Peran Diizinkan | Deskripsi & Kode Status |
| --- | --- | --- | --- | --- |
| `/masuk/` | GET, POST | Publik | Semua | Login email+sandi; redirect `/menunggu-persetujuan/` jika pending; HTTP `429` jika throttled |
| `/daftar/` | GET, POST | Publik | Semua | Registrasi mandiri (`NAKES`, `PJ_KESWA`, `GURU`); menolak `ADMIN`; redirect `/menunggu-persetujuan/` |
| `/keluar/` | POST | Wajib login | Semua | Logout + catat audit; redirect `/masuk/` |
| `/menunggu-persetujuan/` | GET | Publik | Semua | Halaman status menunggu verifikasi Admin |
| `/lupa-kata-sandi/` | GET, POST | Publik | Semua | Permintaan reset sandi non-enumerasi → `/lupa-kata-sandi/terkirim/` |
| `/reset-kata-sandi/<uidb64>/<token>/` | GET, POST | Publik (token) | Pemilik token | Pengaturan ulang kata sandi baru → `/reset-kata-sandi/selesai/` |
| `/profil/` | GET | Wajib login + Approved | Semua peran aktif | Profil akun, institusi/sekolah, link reset sandi |
| `/akses-ditolak/` | GET | Publik | Semua | Halaman error HTTP `403` |
| `/dashboard/` | GET | Wajib login + Approved | `ADMIN`, `PJ_KESWA`, `NAKES` | Dashboard staf Puskesmas (`403` untuk `GURU`) |
| `/admin/persetujuan/` | GET, POST | Wajib login + Approved | `ADMIN` saja | Cari/filter user, Setujui/Tolak/Nonaktifkan (`403` untuk selain `ADMIN`) |
| `/audit/` | GET | Wajib login + Approved | `ADMIN`, `PJ_KESWA`, `NAKES` | Log audit terbaru (`403` untuk `GURU`) |
| `/sekolah/` | GET, POST | Wajib login + Approved | `ADMIN`, `PJ_KESWA`, `NAKES` | Master sekolah & alias (`403` untuk `GURU`) |
| `/peserta/` | GET, POST | Wajib login + Approved | `ADMIN`, `PJ_KESWA`, `NAKES` | Pencarian, filter kelas `1–12`, tambah peserta (`403` untuk `GURU`) |
| `/peserta/sasaran/` | GET, POST | Wajib login + Approved | `ADMIN`, `PJ_KESWA`, `NAKES` | Target sasaran agregat & individu (`403` untuk `GURU`) |
| `/import/` | GET, POST | Wajib login + Approved | `ADMIN`, `PJ_KESWA`, `NAKES` | Unggah & riwayat batch Excel/CSV (`403` untuk `GURU`) |
| `/import/<uuid:batch_id>/` | GET, POST | Wajib login + Approved | `ADMIN`, `PJ_KESWA`, `NAKES` | Pratinjau staging, rekonsiliasi `NEEDS_REVIEW`, commit, rollback |
| `/import/<uuid:batch_id>/gagal.csv` | GET | Wajib login + Approved | `ADMIN`, `PJ_KESWA`, `NAKES` | Unduh baris gagal CSV anti-*formula injection* |
| `/guru/dashboard/` | GET | Wajib login + Approved | `GURU` saja | Dashboard khusus sekolah sendiri (`405` pada `POST`, `403` peran lain) |
| `/guru/hasil-skrining/` | GET | Wajib login + Approved | `GURU` saja | Modul *read-only* hasil skrining sekolah sendiri |
| `/guru/indikator-risiko/` | GET | Wajib login + Approved | `GURU` saja | Modul *read-only* indikator risiko sekolah sendiri |
| `/guru/dokumentasi/` | GET | Wajib login + Approved | `GURU` saja | Modul *read-only* dokumentasi yang diotorisasi Puskesmas |
