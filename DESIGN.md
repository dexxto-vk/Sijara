# SIJARA — Design System & Pedoman UI/UX (`DESIGN.md`)

**Proyek:** SIJARA (Sistem Informasi Kesehatan Jiwa — Puskesmas Kecamatan Cilandak)  
**Standar Kualitas:** Anti-Slop (Mode During) · WCAG 2.1 AA · Responsif Desktop/Tablet/HP  
**Dial Visual:** `ENERGY 1 (Calm) / RHYTHM 1 (Predictable clinical grid) / MOTION 1 (Hover & state transitions only)`

---

## 1. Identitas Visual & Palet Warna (Terverifikasi WCAG AA)

| Token | Hex | Penggunaan | Kontras Minimum |
| --- | --- | --- | --- |
| `--sijara-teal` | `#135D53` | Aksi utama (tombol primary, judul merek, bar cakupan) | 7.73:1 (teks putih) |
| `--sijara-teal-dark` | `#0F4C44` | Hover tombol primary, teks badge aktif | 8.51:1 (di atas mint) |
| `--sijara-mint` | `#E2F2EF` | Status aktif sidebar, badge peran, permukaan sorotan lembut | - |
| `--sijara-bg` | `#F3F7F6` | Latar belakang halaman utama | - |
| `--sijara-surface` | `#FFFFFF` | Kartu, tabel, modal, sidebar, header | - |
| `--sijara-border` | `#D7E3E0` | Garis tepi kartu, tabel, pemisah panel | >= 3:1 (input) |
| `--sijara-text` | `#102623` | Teks utama | 15.87:1 (di atas putih) |
| `--sijara-muted` | `#455C58` | Label sekunder, metadata, keterangan kolom | 7.18:1 (di atas putih) |
| Status Normal | `#0F4C44` di `#E2F2EF` | Interpretasi `Normal` / `Terverifikasi` / `Aktif` | 8.51:1 |
| Status Ringan/Peringatan | `#854D0E` di `#FEF3C7` | Interpretasi `Ringan` / `Menunggu` / `Konsultasi` | 6.15:1 |
| Status Berat/Segera | `#991B1B` di `#FEE2E2` | Interpretasi `Berat` / `Flag Q8–Q11` / `Terindikasi` | 6.80:1 |

## 2. Branding Institusi (Aset Asli Tanpa Modifikasi Desain)
- Wajib memakai berkas logo asli di `static/img/`:
  1. `logo_pkm_cilandak.png` (Puskesmas Kecamatan Cilandak)
  2. `logo_kemenkes.png` (Kementerian Kesehatan RI)
  3. `logo_trisakti.png` (Universitas Trisakti)
- Proporsi dan warna asli wajib dipertahankan; dilarang mengganti dengan ikon generik atau logo hasil generatif.

## 3. Tipografi & Prinsip Copywriting Efektif
- **Jenis huruf:** `Plus Jakarta Sans` dengan fallback sans-serif sistem (`-apple-system, BlinkMacSystemFont, Segoe UI, Roboto`).
- **Bahasa:** Seluruh teks antarmuka dalam **Bahasa Indonesia** yang padat, lugas, dan efektif.
- **Larangan teks:** Dilarang menggunakan *em dash* (`—`) pada teks UI, hindari jargon teknis yang tidak perlu (seperti *"Target agregat"* atau *"Individu unik"* di kartu KPI), dan hindari judul berulang (cukup `Dashboard`, `Peserta`, `Sekolah & Alias`, `Import Data`).
- **Label klinis MMYS:** Tampilkan ringkas di tabel/badge (**Normal / Ringan / Berat** terpisah Ansietas & Depresi); tampilkan redaksi aman klinis (*Kemungkinan gejala ringan / berat*) pada detail laporan agar tidak menyiratkan diagnosis psikiatri.

## 4. Aksesibilitas & Tata Letak Responsif
- Target sentuh minimum `44x44px` pada tombol dan kontrol mobile.
- Nol *horizontal overflow* di lebar layar 320px–390px; tabel lebar wajib dibungkus `.table-responsive`.
- Indikator fokus (`:focus-visible`) jelas dengan kontras tinggi; semua modal dan drawer dapat ditutup dengan tombol `Escape`.
- Setiap halaman data wajib menampilkan status kosong (*empty state*), error, dan pesan sukses yang jelas tanpa hanya mengandalkan warna.
