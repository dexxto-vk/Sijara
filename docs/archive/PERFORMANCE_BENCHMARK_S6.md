# Laporan Benchmark Performa Retensi & Arsip — SIJARA Tahap S6 (v0.7.0)

- **Dataset Rollover Sintetis:** **301 peserta**, **401 catatan skrining** (300 skrining 2024 kedaluwarsa + 100 skrining 2026 aktif + 1 kasus *unresolved* 2024)
- **Lingkungan Pengukuran:** Python 3.11.2, Django 5.2.19, SQLite in-memory.

| Tahap Operasi Retensi | Volume Data | Waktu Eksekusi |
|---|---|---:|
| Evaluasi Eligibilitas Berbasis Dependensi (`evaluate_retention_eligibility`) | 401 skrining (301 peserta) | **28,9 ms** |
| Pengarsipan Kasus *Unresolved* Terenkripsi AES-256-GCM (`archive_unresolved_case`) | 1 kasus lengkap + ZIP terenkripsi | **9,8 ms** |
| Export Retensi Paket ZIP + Verifikasi SHA-256 (`create_retention_export`) | 300 catatan skrining kedaluwarsa | **38,2 ms** |
| Pembuatan Purge Preview + Fingerprint SHA-256 (`generate_purge_preview`) | 300 kandidat skrining | **29,3 ms** |
| Eksekusi Purge Simulasi Terotorisasi + `DeletionManifest` (`execute_authorized_purge`) | 300 catatan skrining + relasi dependen | **1.105,3 ms** (~3,7 ms/baris) |

**Kesimpulan:** Seluruh siklus rollover tahunan untuk 400+ catatan selesai dalam waktu ~1,2 detik tanpa memerlukan Celery, Redis, atau layanan eksternal tambahan.
