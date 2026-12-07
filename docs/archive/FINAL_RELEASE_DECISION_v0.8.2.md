# Kompatibilitas Migrasi & Keputusan Rilis Akhir — SIJARA `v0.8.2` (P07.2)

**Tanggal:** 1 Desember 2026  
**Jalur Upgrade:** `v0.8.1` → `v0.8.2` (dan instalasi bersih dari database kosong)

## 1. Kompatibilitas Migrasi (`v0.8.1` → `v0.8.2`)
- **Perubahan Skema Database:** **0 migrasi baru** (seluruh perbaikan P07.2 menggunakan mekanisme row-level locking PostgreSQL `select_for_update()`, ledger eksternal JSONL di luar DB, dan allowlist konfigurasi).
- **`makemigrations --check --dry-run`:** `No changes detected`.
- **Kompatibilitas Data S1–S6:** Seluruh relasi peserta, skrining, hasil algoritma MMYS, kasus, arsip terenkripsi, dan `AuditLog` tetap utuh 100%; aturan skoring klinis MMYS tidak diubah; aktivasi produksi MMYS tetap terkunci; `RetentionPolicy.production_purge_approved` tetap `False`.
- **Kunci Kriptografi Baru (`staging` & `production`):** Wajib menambahkan `DELETION_LEDGER_HMAC_KEY` sebagai kunci ke-5 yang berbeda dari `NIK_ENCRYPTION_KEY`, `ARCHIVE_ENCRYPTION_KEY`, `MFA_ENCRYPTION_KEY`, dan `BACKUP_ENCRYPTION_KEY`.

## 2. Keputusan Rilis Akhir (`v0.8.2`)

**Klasifikasi Saat Ini (Pra-Push CI `v0.8.2`):** **`CONDITIONAL ACCEPTANCE`**

### Dasar Bukti yang Sudah Lulus (Sandbox)
- Validasi lingkungan `restore.sh` fail-closed (menolak env kosong/tidak dikenal/produksi tanpa approval bertanda tangan/tanpa konfirmasi destruktif).
- External deletion ledger HMAC-SHA256 + checkpoint independen (mendeteksi modifikasi, reordering, duplikasi, tail truncation, checkpoint hilang/usang, kunci salah, dan menolak dummy hash `"0"*64`).
- Uji DR dua-database `T0 → T1 → T2` di PostgreSQL 15.20 (catatan purged T1 gagal muncul kembali di DB B; catatan aktif tetap utuh).
- Allowlist database benchmark (`BENCHMARK_ALLOWED_DATABASES`) + metrik ekspor CSV/XLSX nyata (1k & 10k).
- Konkurensi MFA TOTP/recovery code & purge retensi (`select_for_update()`, 4/4 lulus multi-thread di PostgreSQL 15.20; total 86/86 pytest lulus di PG 15.20).
- Supresi komplementer netral (`"Disamarkan demi privasi"`, tidak pernah `<5` untuk nilai `>= 5`) diverifikasi dengan data MMYS sintetis nyata.

### Blocker Tersisa Sebelum Naik ke `ACCEPTED FOR SYNTHETIC PROTOTYPE`
1. **Verifikasi Otoritatif GitHub Actions CI (`v0.8.2`) pada PostgreSQL 16 (`postgres:16-alpine`):** Menjalankan dan mengonfirmasi hijau penuh untuk 86/86 pytest + 4 uji konkurensi PostgreSQL 16 + uji DR `T0 → T1 → T2` PostgreSQL 16 + `pip-audit` 0 kerentanan.
2. **Artefak Browser E2E Nyata (`1366×768`, `768×1024`, `390×844` + 10 Screenshot):** Menjalankan job Browser E2E di GitHub Actions CI (`ubuntu-24.04`) dan mengonfirmasi artefak `sijara-v0.8.2-ci-verification-artifacts` (retensi 14 hari) terunggah bersih (terblokir di sandbox oleh kebijakan Chromium lokal terhadap `127.0.0.1`).
3. **Skala Benchmark 50.000 Peserta / 100.000 Skrining (Opsional di Staging):** Belum dijalankan di sandbox karena batas waktu eksekusi kontainer.

*Catatan: Persetujuan teknis prototipe sintetis ini terpisah sepenuhnya dari otorisasi produksi klinis MMYS maupun otorisasi purge produksi.*
