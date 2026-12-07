# Runbook Pemulihan Bencana (`DISASTER_RECOVERY_RUNBOOK.md`)

## 1. Target Rekomendasi vs Pengukuran Aktual

| Metrik | Target Rekomendasi Produksi | Pengukuran Aktual Saat Ini |
|---|---|---|
| **RPO (Recovery Point Objective)** | ≤ 24 jam (backup harian terenkripsi) atau ≤ 1 jam (dengan WAL archiving/PITR) | Bergantung pada jadwal cron/timer host yang dikonfigurasi operator saat deployment (skrip `backup.sh` siap dijalankan harian) |
| **RTO (Recovery Time Objective)** | ≤ 60 menit | `< 1 menit` untuk dataset mikro sintetis pada pengujian unit/CI; wajib diukur ulang pada dataset nyata saat latihan DR di Staging |

## 2. Prosedur Backup Harian Terjadwal

Konfigurasikan **satu** scheduler tunggal (mis. systemd timer / cron di host) untuk menjalankan backup harian:
```bash
SIJARA_ENVIRONMENT=PRODUCTION \
DATABASE_URL="postgres://..." \
PRIVATE_STORAGE_ROOT="/data/private_storage" \
ARCHIVE_ROOT="/data/archives" \
BACKUP_ENCRYPTION_KEY="<kunci-backup-independen>" \
sh deploy/scripts/backup.sh /mnt/backup_offsite/sijara
```
**Wajib:** Replikasi `/data/external_governance/deletion_ledger.jsonl` dan `/data/external_governance/checkpoints/deletion_ledger.checkpoint.json` ke lokasi terpisah dari paket backup.

## 3. Prosedur Restore Darurat (Fail-Closed & Pre-Verified)

1. Uji terlebih dahulu paket backup pada lingkungan **STAGING**:
   ```bash
   SIJARA_ENVIRONMENT=STAGING \
   DATABASE_URL="postgres://.../sijara_staging" \
   PRIVATE_STORAGE_ROOT="/data/staging_private" \
   ARCHIVE_ROOT="/data/staging_archives" \
   BACKUP_ENCRYPTION_KEY="<kunci-backup>" \
   DELETION_LEDGER_HMAC_KEY="<kunci-ledger>" \
   sh deploy/scripts/restore.sh /path/bkp.sijara.bkp.enc /path/bkp.manifest.json \
     --confirm-destructive-restore \
     --expected-db-name sijara_staging \
     --expected-db-host 127.0.0.1 \
     --ledger-path /data/external_governance/deletion_ledger.jsonl \
     --checkpoint-path /data/external_governance/checkpoints/deletion_ledger.checkpoint.json
   ```
2. `restore.sh` otomatis menjalankan: (a) verifikasi kontrak kunci, (b) verifikasi ledger & checkpoint sebelum mutasi target, (c) dekripsi & verifikasi SHA-256 paket, (d) restore ke DB staging terisolasi + `reconcile_deletions --apply --verify-attachments` (memverifikasi dekripsi AES-GCM & SHA-256 plaintext setiap `CaseDocument`), baru (e) promosi ke target.
3. Untuk **PRODUCTION**, wajib menyertakan `--allow-production-override` dan `--production-approval-file <approval.json>` bertanda tangan HMAC-SHA256 yang belum kedaluwarsa.

## 4. Penanganan Gangguan Kritis

- **Kehilangan Server Total:** Siapkan host baru + volume kosong, pasang 4 kunci dari Secret Manager, ambil salinan `deletion_ledger` + `checkpoint` eksternal, lalu jalankan `restore.sh`.
- **Gangguan Database / Kehabisan Disk:** Pantau `disk_usage.used_pct` melalui `/healthz/ready/`; hentikan worker sementara bila disk > 90%, bersihkan backup lokal kedaluwarsa yang sudah terverifikasi di offsite, lalu verifikasi `run_maintenance`.
