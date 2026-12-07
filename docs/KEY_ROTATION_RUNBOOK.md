# Runbook Rotasi Kunci Kriptografi (`KEY_ROTATION_RUNBOOK.md`)

SIJARA menyediakan perintah orkestrasi idempoten `rotate_crypto_keys` (yang memanfaatkan kembali `rotate_nik_keys` tanpa duplikasi) untuk merotasi seluruh domain kunci tanpa *downtime* pencarian NIK maupun kegagalan login MFA.

## 1. Langkah Rotasi Terkendali (Zero-Loss)

1. **Cadangkan Kondisi Awal:** Jalankan `sh deploy/scripts/backup.sh /path/to/pre_rotation_backups` sebelum rotasi.
2. **Pasang Kunci Baru + Pindahkan Kunci Lama ke `*_PREVIOUS`:**
   - Naikkan `*_KEY_ID` (mis. `k1 -> k2`, `mk1 -> mk2`, `ak1 -> ak2`, `bk1 -> bk2`, `lk1 -> lk2`).
   - Masukkan kunci lama ke `*_PREVIOUS` (format `kid:rahasia`, atau `SIJARA_MASTER_KEY_PREVIOUS` bila merotasi master key).
   - Selama masa transisi, pencarian & deduplikasi NIK tetap utuh melalui `all_nik_hashes()`.
3. **Jalankan Dry-Run:**
   ```bash
   python manage.py rotate_crypto_keys --dry-run --backup-dir /path/to/backups --json
   ```
4. **Eksekusi Rotasi Bertahap & Terverifikasi:**
   ```bash
   python manage.py rotate_crypto_keys --scope all --batch-size 200 --backup-dir /path/to/backups --json
   ```
   Perintah berjalan per-batch atomik (aman dilanjutkan bila terhenti di tengah jalan) dan memverifikasi ulang setiap hasil enkripsi.
5. **Verifikasi Idempotensi (Harus 0 record tersisa):**
   ```bash
   python manage.py rotate_crypto_keys --scope all --backup-dir /path/to/backups --json
   ```
6. **Verifikasi Lampiran & Ledger:**
   ```bash
   python manage.py reconcile_deletions --verify-attachments
   python manage.py run_maintenance --json
   ```
7. **Cabut Kunci Lama (`*_PREVIOUS`):** Setelah seluruh domain terverifikasi `rotated == 0` dan backup baru selesai dibuat menggunakan `BACKUP_ENCRYPTION_KEY` baru, hapus kunci lama dari variabel `*_PREVIOUS` (kecuali `DELETION_LEDGER_HMAC_KEY_PREVIOUS` yang tetap diperlukan untuk memverifikasi entri historis lama pada rantai `deletion_ledger.jsonl`).
