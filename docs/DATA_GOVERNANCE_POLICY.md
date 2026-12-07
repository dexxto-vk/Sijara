# Kebijakan Tata Kelola Siklus Hidup Data — SIJARA `v1.0.0-rc.1`

Dokumen ini mendefinisikan batas tanggung jawab, istilah resmi, hak akses, dan aturan tata kelola data pada **SIJARA (Sistem Informasi Kesehatan Jiwa — Puskesmas Kecamatan Cilandak)** mulai versi `v0.7.0`.

> **Catatan Kepatuhan:** Dokumen ini mendefinisikan kebijakan teknis operasional internal aplikasi SIJARA. Dokumen ini **tidak** mengklaim atau menetapkan masa simpan wajib berdasarkan peraturan perundang-undangan tertentu tanpa tinjauan resmi bagian hukum/rekam medis Puskesmas Kecamatan Cilandak, Dinas Kesehatan DKI Jakarta, dan Kementerian Kesehatan RI. Penetapan masa simpan legal resmi wajib dikonfirmasi sebelum aktivasi *production purge*.

---

## 1. Pemisahan Tegas Empat Konsep Siklus Hidup Data

SIJARA memisahkan secara eksplisit empat proses yang tidak boleh dicampuradukkan:

| Konsep | Tujuan | Dampak pada Basis Data Operasional | Sifat |
|---|---|---|---|
| **1. Retensi Operasional** | Menjaga basis data aktif tetap ringkas pada **tahun kalender berjalan + 1 tahun kalender sebelumnya** (mis. pada tahun 2026: 2026 & 2025 aktif; ≤ 2024 kedaluwarsa). | Data tetap aktif untuk skrining, kasus, dan dashboard operasional. | Terjadwal & otomatis dievaluasi. |
| **2. Pengarsipan Historis (*Historical Archiving*)** | Menyimpan kasus tindak lanjut *unresolved* atau paket historis secara aman di luar beban kerja operasional. | Kasus ditandai `is_archived=True` (*read-only/immutable*, dikeluarkan dari antrean kasus aktif & analitik operasional); paket disimpan terenkripsi **AES-256-GCM** di `ARCHIVE_ROOT` (dengan kompatibilitas baca arsip legacy). | Dapat dipulihkan terkendali oleh `ADMIN` / `PJ_KESWA`. |
| **3. Penghapusan Permanen (*Permanent Purge*)** | Menghapus data operasional kedaluwarsa setelah ekspor terverifikasi, arsip kasus *unresolved* lengkap, dan bebas *Legal Hold*. | Rekaman kedaluwarsa dihapus permanen dari tabel operasional; jejak audit (`LifecycleEvent`) dan `DeletionManifest` tetap disimpan (*append-only*). | **Tidak dapat dibatalkan**; terkunci 2 lapis. |
| **4. Retensi Backup (*Backup Retention*)** | Melindungi infrastruktur dari kegagalan perangkat keras atau kesalahan operasional jangka pendek. | Diatur pada lapisan infrastruktur backup terpisah + wajib rekonsiliasi `DeletionManifest` saat restore. | Sementara & berotasi. |

---

## 2. Aturan Evaluasi Kelayakan Retensi Berbasis Dependensi

Evaluasi eligibilitas (`evaluate_retention_eligibility`) menggunakan logika **tahun kalender** (`screening_date.year < current_year - 1`), dengan perlindungan dependensi berikut:
- **Tanggal Hilang / Tidak Valid:** Rekaman dengan `screening_date` kosong atau tidak valid ditandai `REVIEW_REQUIRED` dan **diblokir** dari purge otomatis.
- **Kasus Tindak Lanjut Belum Selesai (*Unresolved*):** Rekaman yang memiliki `FollowUpCase` aktif (belum `CLOSED`/`SELESAI` dan belum diarsipkan) ditandai `ARCHIVABLE_UNRESOLVED_CASE` dan **wajib diarsipkan terlebih dahulu** sebelum purge diizinkan.
- **Legal Hold Aktif:** Setiap peserta, kasus, atau batch yang berada di bawah `LegalHold` aktif (`is_active=True`) ditandai `HELD_BY_LEGAL_HOLD` dan **kebal terhadap purge**.
- **Peserta Lintas Tahun (*Multi-Year Participant*):** Jika seorang peserta memiliki rekaman kedaluwarsa (mis. 2024) sekaligus rekaman aktif (mis. 2025/2026), hanya rekaman skrining 2024 yang memenuhi syarat purge—identitas `Participant` **tetap dipertahankan**.

---

## 3. Matriks Hak Akses (RBAC) Modul Retensi & Arsip

| Peran | Dashboard Retensi (`/retensi/`) | Ekspor & Dry-Run Preview | Arsip Kasus Unresolved | Restorasi Arsip | Eksekusi Permanent Purge | Ubah Kebijakan / Approve Production Purge |
|---|---|---|---|---|---|---|
| **ADMIN** | Baca & Kelola | Ya | Ya | Ya (dengan justifikasi tertulis) | Ya (2 lapis + justifikasi) | Ya |
| **PJ_KESWA** | Baca & Kelola | Ya | Ya | Ya (dengan justifikasi tertulis) | Tidak (hanya `ADMIN`) | Baca saja |
| **NAKES** | Baca saja | Tidak | Tidak | Tidak (unduh arsip penuh diblokir 403) | Tidak | Tidak |
| **GURU** | **Blokir (HTTP 403)** | **Blokir (HTTP 403)** | **Blokir (HTTP 403)** | **Blokir (HTTP 403)** | **Blokir (HTTP 403)** | **Blokir (HTTP 403)** |

---

## 4. Tata Kelola Keamanan & Enkripsi Arsip

1. **Pemisahan Kunci:** Enkripsi arsip menggunakan `ARCHIVE_ENCRYPTION_KEY` (AES-256-GCM, amplop berversi `SIJARA_ARC_V1`) yang terpisah total dari `NIK_ENCRYPTION_KEY`.
2. **Rotasi Kunci:** Didukung melalui `ARCHIVE_ENCRYPTION_KEY_ID` dan `ARCHIVE_ENCRYPTION_KEY_PREVIOUS` sehingga arsip lama tetap dapat didekripsi selama masa transisi rotasi kunci.
3. **Zero Plaintext Leakage:** Manifest arsip dan metadata database dilarang memuat NIK plaintext, jawaban rinci Q7–Q11, atau narasi klinis.
4. **Retensi File `ReportRun`:**
   - File laporan sensitif kedaluwarsa dalam **7 hari** sejak `created_at`.
   - File laporan non-sensitif kedaluwarsa dalam **90 hari** sejak `created_at`.
   - Pengunduhan file **tidak** memperpanjang masa berlaku; setelah file fisik dihapus, metadata `ReportRun` tetap bersifat *immutable* untuk jejak audit.

---

## 5. Pengendalian 2 Lapis untuk Permanent Purge

1. **Lapis 1 — Kunci Kebijakan Global:** `RetentionPolicy.production_purge_approved` bernilai `False` secara default. Penghapusan permanen data produksi diblokir secara teknis sampai ada persetujuan formal pimpinan/tata kelola Puskesmas yang dicatat pada sistem.
2. **Lapis 2 — Otorisasi Per-Batch:** Setiap eksekusi purge membutuhkan:
   - `Purge Preview` selesai dengan *snapshot* kandidat & *fingerprint* SHA-256.
   - Paket `RetentionExport` berstatus `EXPORT_COMPLETED` dengan verifikasi SHA-256 langsung ke file fisik.
   - Nol kasus *unresolved* kedaluwarsa yang belum diarsipkan, nol `LegalHold` aktif, dan nol rekaman `REVIEW_REQUIRED`.
   - Revalidasi kandidat sesaat sebelum hapus (rekaman yang berubah setelah preview otomatis dikecualikan).
   - Otorisasi eksplisit `ADMIN` beserta justifikasi tertulis.
