# Kebijakan Retensi Data & Rekonsiliasi Rekam Medis (`DATA_RETENTION_POLICY.md`)

> **Peringatan Kepatuhan Hukum:** Pengaturan teknis `RetentionPolicy.production_purge_approved` pada SIJARA **dikunci permanen pada nilai `False` secara default**. Aktivasi penghapusan permanen data produksi **dilarang** sebelum ada ketetapan tertulis dari Kepala Puskesmas Kecamatan Cilandak, tim rekam medis, dan Dinas Kesehatan DKI Jakarta.

## 1. Perbedaan Retensi Operasional Aplikasi vs Retensi Hukum Rekam Medis

- **Permenkes No. 24 Tahun 2022 tentang Rekam Medis (Pasal 39):** Data Rekam Medis Elektronik pada fasilitas pelayanan kesehatan wajib disimpan paling singkat **25 (dua puluh lima) tahun** sejak tanggal kunjungan terakhir pasien.
- **Jendela Operasional Default SIJARA (`2 tahun kalender`):** Dirancang khusus untuk menjaga kinerja basis data operasional melalui mekanisme **Ekspor Historis Terverifikasi + Arsip Kasus Unresolved Terenkripsi (`SIJARA_ARC_V1`)**, BUKAN sebagai penetapan masa musnah hukum rekam medis.
- Apabila SIJARA ditetapkan oleh institusi sebagai bagian resmi Rekam Medis Elektronik Puskesmas, maka retensi operasional wajib diperpanjang atau ekspor/arsip historis wajib dipelihara secara hukum minimal 25 tahun (dan *permanent purge* operasional tidak boleh memusnahkan satu-satunya salinan rekam medis).

## 2. Retensi Berkas Turunan & Log Audit

| Kategori Data | Kebijakan Retensi Teknis | Mekanisme Pembersihan |
|---|---|---|
| File fisik `ReportRun` sensitif | 7 hari sejak `created_at` (metadata tetap *immutable*) | `python manage.py run_maintenance` (verify-before-delete) |
| File fisik `ReportRun` non-sensitif | 90 hari sejak `created_at` (metadata tetap *immutable*) | `python manage.py run_maintenance` (verify-before-delete) |
| Paket Backup Terenkripsi | 30 hari (dapat disesuaikan kebijakan infrastruktur) | Rotasi backup terjadwal |
| `AuditEvent` (`AuditLog`) | **Append-only** (tidak pernah dihapus oleh purge operasional; kebijakan arsip terpisah ≥ 5–25 tahun) | Dilindungi ORM & Admin |
| `DeletionManifest` & `deletion_ledger.jsonl` | **Permanen / Append-only** (mencegah data purged bangkit saat restore) | Tidak pernah dihapus |
