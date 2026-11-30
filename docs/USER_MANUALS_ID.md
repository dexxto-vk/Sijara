# Panduan Pengguna & Pemecahan Masalah (Bahasa Indonesia) — SIJARA v0.8.0

Panduan ringkas operasional untuk seluruh peran pengguna **SIJARA — Puskesmas Kecamatan Cilandak**.

---

## 1. Manual Administrator (`ADMIN`)

1. **Persetujuan Akun Baru (`/admin/persetujuan/`):** Tinjau pendaftaran Nakes, PJ Keswa, atau Guru. Untuk akun Guru, wajib memilih sekolah penugasan sebelum menyetujui.
2. **Aktivasi MFA Wajib (Staging/Produksi):** Saat masuk pertama kali di lingkungan staging/produksi, pindai/masukkan kunci rahasia ke aplikasi autentikator (Google Authenticator / Aegis / FreeOTP), masukkan kode 6 digit, lalu simpan **8 kode pemulihan sekali pakai** di tempat aman.
3. **Reset MFA Pengguna:** Jika staf kehilangan perangkat autentikator, Administrator lain dapat mereset MFA pengguna tersebut dengan mengisi justifikasi tertulis minimal 10 karakter.
4. **Tata Kelola Algoritma (`/skrining/algoritma/`):** Kelola versi draf & simulasi. Aktivasi produksi hanya boleh dilakukan **setelah** PJ Keswa memberikan *sign-off* klinis terdokumentasi.
5. **Retensi & Arsip (`/retensi/`):** Evaluasi data kedaluwarsa (> 2 tahun kalender), buat paket ekspor SHA-256, pastikan seluruh kasus *unresolved* sudah diarsipkan, jalankan `Purge Preview` (dry-run), dan pertahankan `production_purge_approved=False` sampai ada persetujuan formal pimpinan.

---

## 2. Manual PJ Kesehatan Jiwa & Tenaga Kesehatan (`PJ_KESWA` & `NAKES`)

1. **Impor Massal & Input Manual (`/import/` & `/peserta/`):** Unggah berkas CSV/XLSX, petakan kolom, tinjau duplikasi 4-tier, lalu commit. Jika terjadi kesalahan impor, gunakan fitur *Rollback Batch* yang aman.
2. **Skrining & Tindak Lanjut Kasus (`/skrining/hasil/` & `/kasus/`):** Buka kasus tindak lanjut dari hasil skrining, tetapkan prioritas manual (sistem tidak menetapkan prioritas klinis otomatis), catat tindak lanjut, unggah lampiran privat (JPG/PNG/WEBP ≤ 5 MB atau PDF ≤ 10 MB), dan kelola rujukan.
3. **Berbagi Dokumen ke Sekolah:** Gunakan fitur buat **Salinan Sekolah Tersanitasi** agar data klinis sensitif dan Q7–Q11 tidak pernah bocor ke sekolah.
4. **Analitik & Laporan (`/analitik/`):** Pilih periode pelaporan dan sumber denominator cakupan, susun laporan kustom, lalu unduh `ReportRun` dari penyimpanan privat (kedaluwarsa otomatis 7 hari untuk sensitif, 90 hari untuk non-sensitif).
5. **Khusus `PJ_KESWA`:** Berwenang melakukan *sign-off* klinis algoritma MMYS, ekspor sensitif berjustifikasi, serta restorasi arsip kasus *unresolved* dengan justifikasi tertulis.

---

## 3. Manual Guru UKS / Sekolah (`GURU`)

1. **Akses Terbatas Sekolah Sendiri (`/guru/dashboard/`):** Anda hanya dapat melihat ringkasan cakupan dan statistik milik sekolah tempat Anda ditugaskan.
2. **Privasi Kelompok Kecil:** Angka 1–4 pada kategori sensitif ditampilkan sebagai `<5 (disamarkan demi privasi)` demi melindungi kerahasiaan siswa.
3. **Hasil & Status Koordinasi (`/guru/hasil-skrining/`, `/guru/indikator-risiko/`, `/guru/dokumentasi/`):** Menampilkan status koordinasi umum dan salinan dokumen yang secara resmi diotorisasi Puskesmas tanpa NIK, tanpa detail Q7–Q11, dan tanpa catatan klinis.

---

## 4. Pemecahan Masalah (Troubleshooting Guide)

| Gejala | Penyebab Umum | Solusi |
|---|---|---|
| **HTTP 429 (Terlalu banyak percobaan)** | Salah sandi atau salah kode OTP 5 kali berturut-turut. | Tunggu 10 menit hingga jendela rate-limit berakhir, atau gunakan kode pemulihan MFA yang belum dipakai. |
| **Kode OTP ditolak ("sudah pernah digunakan")** | Proteksi *anti-replay* menolak pemakaian ulang kode 6 digit dalam jendela 30 detik yang sama. | Tunggu pergantian kode 30 detik berikutnya di aplikasi autentikator. |
| **Upload lampiran/impor ditolak** | Ekstensi atau *magic-bytes* file tidak cocok (mis. file rusak atau diubah ekstensi secara manual). | Pastikan file benar-benar berformat JPG/PNG/WEBP/PDF (lampiran) atau CSV/XLSX valid (impor). |
| **`/healthz/` mengembalikan HTTP 503** | Koneksi PostgreSQL terputus atau direktori `PRIVATE_STORAGE_ROOT` tidak dapat ditulis. | Periksa status container `db` (`docker compose ps`) dan izin kepemilikan volume `/data/private_storage`. |
| **Gagal menjalankan `staging`/`production`** | Variabel `NIK_ENCRYPTION_KEY`, `ARCHIVE_ENCRYPTION_KEY`, dan `MFA_ENCRYPTION_KEY` kosong atau sama. | Pastikan ketiga kunci diisi di `.env` dengan nilai acak yang **berbeda satu sama lain**. |
