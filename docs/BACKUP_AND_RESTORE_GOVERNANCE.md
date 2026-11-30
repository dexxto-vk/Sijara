# Tata Kelola Backup, Restore & Rekonsiliasi Penghapusan — SIJARA v0.7.0

Dokumen ini menetapkan prosedur operasional pencadangan (*backup*), pemulihan (*restore*), verifikasi integritas arsip terenkripsi, serta rekonsiliasi penghapusan (*deletion reconciliation*) untuk memastikan data yang telah dihapus permanen melalui **P06 Retention Engine** tidak kembali masuk (*reintroduced*) saat terjadi pemulihan sistem.

---

## 1. Ruang Lingkup Aset yang Dicadangkan

Sistem SIJARA memiliki tiga komponen penyimpanan kritis yang harus dicadangkan secara terkoordinasi, namun dengan isolasi kunci kriptografi yang ketat:

1. **Basis Data Operasional (PostgreSQL 16 pada produksi):**
   - Menyimpan entitas peserta, sekolah, rekaman skrining aktif (2 tahun kalender berjalan), hasil skoring, kasus tindak lanjut, catatan audit (`AuditLog`, `LifecycleEvent`), metadata `ReportRun`, metadata `ArchiveRecord`, serta `DeletionManifest`.
2. **Penyimpanan Privat (`PRIVATE_STORAGE_ROOT`):**
   - `PRIVATE_STORAGE_ROOT/archives/` — paket arsip terenkripsi AES-256-GCM (`SIJARA_ARC_V1`) untuk kasus tindak lanjut *unresolved* dan riwayat operasional.
   - `PRIVATE_STORAGE_ROOT/retention_exports/` — paket ekspor retensi pra-penghapusan beserta manifest SHA-256.
   - `PRIVATE_STORAGE_ROOT/reports/` — file keluaran `ReportRun` sementara (kedaluwarsa otomatis 7 hari untuk sensitif, 90 hari untuk non-sensitif).
   - `PRIVATE_STORAGE_ROOT/case_exports/` & lampiran dokumentasi kasus.
3. **Kunci Kriptografi (Terpisah dari Backup Basis Data & Storage):**
   - `NIK_ENCRYPTION_KEY` (khusus enkripsi NIK di kolom database).
   - `ARCHIVE_ENCRYPTION_KEY`, `ARCHIVE_ENCRYPTION_KEY_ID`, `ARCHIVE_ENCRYPTION_KEY_PREVIOUS` (khusus enkripsi arsip AES-256-GCM).
   - **Aturan Wajib:** Kunci enkripsi **dilarang** disimpan di dalam dump database, arsip `PRIVATE_STORAGE_ROOT`, atau repositori Git. Simpan kunci hanya di *secret manager* atau brankas kunci terpisah dengan akses terbatas Administrator.

---

## 2. Kebijakan Masa Berlaku Backup

- Masa retensi backup infrastruktur ditetapkan secara terpisah dari retensi operasional basis data (2 tahun kalender) dan arsip historis.
- Nilai default yang dapat dikonfigurasi pada `RetentionPolicy.backup_retention_days` (default awal: `30` hari untuk simulasi/operasional awal) harus disesuaikan oleh Administrator infrastruktur Puskesmas bersama unit TI/Dinas Kesehatan sebelum go-live.
- Backup yang telah melampaui masa kedaluwarsa harus dihapus atau di-rotasi sesuai kebijakan infrastruktur agar salinan data lama yang telah di-purge tidak menetap tanpa batas.

---

## 3. Mekanisme Rekonsiliasi Penghapusan (`DeletionManifest`)

Ketika penghapusan permanen yang telah diotorisasi dijalankan (`execute_authorized_purge`) atau file `ReportRun` kedaluwarsa dihapus (`purge_expired_report_files`), SIJARA secara otomatis menulis entri *append-only* ke tabel `retention_deletion_manifest` (`DeletionManifest`):

| Kolom | Fungsi |
|---|---|
| `manifest_code` | Kode unik manifest (mis. `DEL-2026-0001`). |
| `batch` | Referensi ke `RetentionBatch` terkait (jika berasal dari purge tahunan). |
| `target_model` | Nama model yang dihapus (`ScreeningRecord`, `ReportRunFile`, dll.). |
| `deleted_identifiers_json` | Daftar ID / kode rekaman yang dihapus permanen (tanpa menyertakan NIK atau narasi klinis plaintext). |
| `deleted_count` | Jumlah total rekaman/file yang dihapus. |
| `executed_by` & `executed_at` | Akun `ADMIN` pelaksana dan stempel waktu UTC. |
| `reconciliation_status` | `PENDING_BACKUP_RECONCILIATION` → `RECONCILED`. |

### Prosedur Wajib Pasca-Restore Database dari Backup Lama
Jika terjadi insiden yang memaksa pemulihan database dari *snapshot* backup sebelum tanggal eksekusi purge:
1. **Jangan buka akses operasional dulu** (aktifkan *maintenance mode*).
2. Ambil daftar seluruh `DeletionManifest` yang dibuat setelah stempel waktu *snapshot* backup tersebut (dari salinan log audit eksternal atau manifest ekspor).
3. Jalankan rekonsiliasi untuk menghapus ulang seluruh `deleted_identifiers_json` yang muncul kembali dari *snapshot* backup lama.
4. Catat penyelesaian rekonsiliasi pada `LifecycleEvent` dan ubah status manifest menjadi `RECONCILED`.
5. Setelah verifikasi selesai, barulah layanan dibuka kembali untuk pengguna.

---

## 4. Verifikasi Integritas Arsip Pasca-Restore

Setelah pemulihan `PRIVATE_STORAGE_ROOT/archives/` dan database:
1. Jalankan pemeriksaan integritas untuk setiap `ArchiveRecord` aktif:
   - Cocokkan **SHA-256 terenkripsi** (`encrypted_sha256`) file fisik di disk dengan catatan di database.
   - Uji dekripsi amplop `SIJARA_ARC_V1` menggunakan `ARCHIVE_ENCRYPTION_KEY` (atau `ARCHIVE_ENCRYPTION_KEY_PREVIOUS` jika arsip dibuat sebelum rotasi kunci) untuk memastikan **AES-256-GCM authentication tag** valid.
   - Cocokkan **SHA-256 plaintext** (`plaintext_sha256`) paket ZIP hasil dekripsi terhadap nilai di manifest terenkripsi.
2. Jika ditemukan ketidakcocokan checksum atau kegagalan tag GCM, tandai paket sebagai korup, hentikan restorasi paket tersebut, dan eskalasikan ke Administrator & PJ Keswa.

---

## 5. Urutan Pemulihan Bencana (Disaster Recovery Runbook)

1. Pulihkan basis data PostgreSQL 16 dari *snapshot* terakhir yang tervalidasi.
2. Pulihkan direktori `PRIVATE_STORAGE_ROOT` dari *snapshot* penyimpanan privat yang sinkron.
3. Suntikkan variabel lingkungan kunci (`NIK_ENCRYPTION_KEY`, `ARCHIVE_ENCRYPTION_KEY`, `ARCHIVE_ENCRYPTION_KEY_ID`, dan bila perlu `ARCHIVE_ENCRYPTION_KEY_PREVIOUS`) dari *secret manager*.
4. Jalankan `python .\manage.py check --deploy` dan verifikasi konektivitas database.
5. Jalankan prosedur **Rekonsiliasi `DeletionManifest`** (Bagian 3) jika *snapshot* lebih lama dari jadwal purge terakhir.
6. Jalankan **Verifikasi Integritas Arsip** (Bagian 4) untuk seluruh `ArchiveRecord`.
7. Uji masuk sebagai `ADMIN` dan periksa halaman `/retensi/` serta `/retensi/arsip/` sebelum membuka akses publik/internal Puskesmas.
