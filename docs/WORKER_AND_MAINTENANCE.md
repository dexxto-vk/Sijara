# Operasional Import Worker & Pemeliharaan Rutin (`WORKER_AND_MAINTENANCE.md`)

## 1. Arsitektur Worker Berbasis Basis Data (`run_import_worker`)

- Menjalankan dua jenis pekerjaan (`ImportJob`):
  - `STAGE`: staging asinkron berkas besar (> `IMPORT_ASYNC_STAGING_BYTES`, default 1 MB) dari berkas sementara terenkripsi `SIJARA_DOC_V1` di `PRIVATE_STORAGE_ROOT/import_uploads/` (otomatis dihapus setelah staging selesai).
  - `COMMIT`: penyimpanan batch besar (> `IMPORT_ASYNC_ROW_THRESHOLD`, default 500 baris) dengan *bulk* ORM dan `IdSequence.next_range`.
- **Keandalan & Pemulihan Crash:**
  - Setiap klaim menggunakan `SELECT ... FOR UPDATE SKIP LOCKED` dan `lease_token` unik + `lease_expires_at` (default 300 detik).
  - *Heartbeat* progres memperpanjang lease hanya jika `lease_token` masih cocok (*fencing guard* mencegah worker zombie menimpa status worker baru).
  - `reclaim_stale_import_jobs()` memulihkan job `RUNNING` yang melewati `lease_expires_at`: (1) jika batch sudah `COMMITTED` saat crash terjadi, job langsung diselesaikan `COMPLETED` tanpa commit ganda; (2) jika `attempt_count < max_attempts` (3), job diantrekan ulang otomatis; (3) jika batas percobaan habis, job ditandai `FAILED` dan batch dikembalikan ke `VALIDATED` agar tidak pernah macet permanen di `PROCESSING`.

## 2. Koordinasi Scheduler & Anti-Starvation Maintenance

- `run_import_worker` memeriksa jadwal `--maintenance-interval` (default 3600 detik) pada **setiap iterasi loop sebelum `continue`**, sehingga antrean impor yang sibuk **tidak pernah menunda `run_maintenance` tanpa batas**.
- **Aturan Scheduler Tunggal:** Jika Anda menjalankan `run_import_worker` dengan `--maintenance-interval 3600`, **jangan** menambah cron terpisah untuk `run_maintenance` (atau setel `--maintenance-interval 0` jika memilih cron host). Sekalipun terjadi tumpang tindih, `run_maintenance` dilindungi kunci eksklusif lintas-proses `maintenance.lock`.
- **Verify Before Delete:** `run_maintenance` selalu memverifikasi integritas `deletion_ledger.jsonl` & checkpoint **terlebih dahulu** sebelum menghapus berkas fisik `ReportRun` kedaluwarsa.
