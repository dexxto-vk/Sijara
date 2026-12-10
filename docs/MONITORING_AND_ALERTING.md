# Panduan Monitoring & Alerting SIJARA (`MONITORING_AND_ALERTING.md`)

## 1. Pemisahan Endpoint Kesehatan

| Endpoint | Akses | Tujuan | Efek ke Disk |
|---|---|---|---|
| `GET /healthz/` | Publik (load balancer / Docker) | Liveness & konektivitas DB + keterbacaan volume privat (`{"status": "ok"}`) | **0 tulis disk** (aman dari DoS I/O) |
| `GET /healthz/ready/` | Terbatas (`ADMIN` atau header `X-Sijara-Health-Token`) | Diagnostik internal: versi aplikasi/format, DB, `PRIVATE_STORAGE_ROOT`, `ARCHIVE_ROOT`, backlog `ImportJob`, `worker_heartbeat`, `last_maintenance`, status `deletion_ledger`, `disk_usage` | **0 tulis disk** |

## 2. Ambang Peringatan (*Alerting Thresholds*) yang Direkomendasikan

- **Ketersediaan Web/DB:** `GET /healthz/` bukan HTTP 200 selama > 2 menit → *Alert SEV-1*.
- **Worker Heartbeat:** Selisih `worker_heartbeat.heartbeat_at_utc` > 180 detik → *Alert SEV-2* (terpasang juga pada Docker `healthcheck` service `worker`).
- **Import Queue Backlog:** `import_queue_backlog.failed > 0` atau `queued > 20` selama > 15 menit → *Alert SEV-3*.
- **Pemeliharaan & Ledger:** `last_maintenance` > 26 jam atau `deletion_ledger.ledger_exists != deletion_ledger.checkpoint_exists` → *Alert SEV-2*.
- **Ruang Disk:** `disk_usage.used_pct >= 80%` (Warning) / `>= 90%` (Critical).
- **Backup Harian:** Tidak ada berkas `*.sijara.bkp.enc` baru dalam 26 jam atau exit code `backup.sh != 0` → *Alert SEV-2*.
- **Error Rate HTTP 5xx:** Log JSON Docker (`max-size: 20m`, `max-file: 5`) dikirim ke agregator log terpusat (mis. Loki/ELK) dengan alert lonjakan 5xx.
