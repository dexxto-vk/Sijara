# Manajemen Kunci Kriptografi SIJARA (`CRYPTOGRAPHIC_KEY_MANAGEMENT.md`)

## 1. Domain Kunci & Format Amplop

| Domain | Format Amplop | Algoritma | Variabel Aktif | Variabel Sebelumnya (Rotasi) |
|---|---|---|---|---|
| NIK Peserta | `v2:<key_id>:<b64>` | AES-256-GCM + AAD `key_id` | `NIK_ENCRYPTION_KEY` (`NIK_ENCRYPTION_KEY_ID`) | `NIK_ENCRYPTION_KEY_PREVIOUS` / `SIJARA_MASTER_KEY_PREVIOUS` |
| Indeks Pencarian NIK | Hex 64-char | HMAC-SHA256 keyed pepper | `NIK_HASH_PEPPER` | `NIK_HASH_PEPPER_PREVIOUS` / `SIJARA_MASTER_KEY_PREVIOUS` |
| Rahasia TOTP MFA | `SIJARA_MFA_V1:<key_id>:<b64>` | AES-256-GCM + AAD `key_id` | `MFA_ENCRYPTION_KEY` (`MFA_ENCRYPTION_KEY_ID`) | `MFA_ENCRYPTION_KEY_PREVIOUS` / `SIJARA_MASTER_KEY_PREVIOUS` |
| Dokumen Kasus | `SIJARA_DOC_V1:<key_id>:<nonce><ct>` | AES-256-GCM + AAD `SIJARA_DOC_V1:<key_id>` | `ARCHIVE_ENCRYPTION_KEY` (`ARCHIVE_ENCRYPTION_KEY_ID`) | `ARCHIVE_ENCRYPTION_KEY_PREVIOUS` / `SIJARA_MASTER_KEY_PREVIOUS` |
| Arsip Kasus | `SIJARA_ARC_V1\n<key_id>:<nonce>\n<ct>` | AES-256-GCM + SHA-256 luar/dalam | `ARCHIVE_ENCRYPTION_KEY` (`ARCHIVE_ENCRYPTION_KEY_ID`) | `ARCHIVE_ENCRYPTION_KEY_PREVIOUS` / `SIJARA_MASTER_KEY_PREVIOUS` |
| Backup Penuh | `SIJARA_BKP_V1\n<key_id>:<nonce>\n<ct>` | AES-256-GCM + SHA-256 berlapis | `BACKUP_ENCRYPTION_KEY` (`BACKUP_ENCRYPTION_KEY_ID`) | `BACKUP_ENCRYPTION_KEY_PREVIOUS` / `SIJARA_MASTER_KEY_PREVIOUS` |
| Deletion Ledger & Approval | JSONL + Checkpoint HMAC | HMAC-SHA256 + `prev_hash` chain | `DELETION_LEDGER_HMAC_KEY` (`DELETION_LEDGER_HMAC_KEY_ID`) | `DELETION_LEDGER_HMAC_KEY_PREVIOUS` / `SIJARA_MASTER_KEY_PREVIOUS` |

## 2. Prinsip Isolasi & Penanganan Kehilangan Kunci

- **Pemisahan Rahasia:** Kunci **tidak pernah** dimasukkan ke dalam paket backup, manifest JSON, log aplikasi, pesan exception, maupun repositori Git.
- **Penyimpanan Kunci:** Simpan salinan terpisah pada Secret Manager atau brankas fisik terkunci dengan kontrol dua orang (*dual custody*) antara Administrator TI dan Kepala/PJ Tata Usaha Puskesmas.
- **Kehilangan Kunci:** Karena seluruh enkripsi menggunakan AES-256-GCM terautentikasi tanpa *backdoor*, kehilangan total kunci aktif + cadangan menyebabkan data terenkripsi pada domain terkait tidak dapat didekripsi. Wajib uji prosedur pemulihan kunci setiap 6 bulan di lingkungan Staging.
