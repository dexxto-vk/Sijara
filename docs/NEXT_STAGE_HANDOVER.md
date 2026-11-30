# Dokumen Serah Terima ke Tahap Berikutnya (Handover S3 → S4)

- **Versi Saat Ini:** `0.4.0` (Tahap S3 — Clinical Scoring Engine MMYS 10–18 tahun selesai & teruji 51/51 `pytest`).
- **Status:** **Berhenti menunggu penerimaan eksplisit pemilik proyek** sebelum memulai Tahap S4.

## Ringkasan Kesiapan untuk Tahap S4 (Case Management & Follow-Up Workflow)
1. **Pemicu Kasus Tersedia di Database:**
   - `ScreeningResult` (`anxiety_category` / `depression_category` `RINGAN` atau `BERAT`, `completion_status` `INCOMPLETE`/`INVALID`) dan `RiskIndicator` (`q7`–`q11` dengan `priority_status` `IMMEDIATE_SAFETY_REVIEW` / `CLINICAL_REVIEW_REQUIRED`) sudah terindeks dan terhubung langsung ke `ScreeningRecord` dan `Participant`.
2. **Batas Privasi Portal Guru Sudah Terpasang:**
   - Seluruh tampilan Portal Guru melalui `visible_teacher_results_sanitized` tidak pernah menyingkap detail `Q7`–`Q11`, NIK, maupun catatan klinis. Pada Tahap S4, menu *Dokumentasi Tindak Lanjut* Guru cukup menampilkan catatan/arahan yang secara eksplisit ditandai `authorized_for_school=True` oleh staf Puskesmas.
3. **Prasyarat Sebelum Memulai S4:**
   - Penerimaan resmi Tahap S3 oleh pemilik proyek (termasuk pengujian lokal di Windows PowerShell dan *push* ke GitHub).
   - Klarifikasi alur status tindak lanjut kasus Puskesmas Kecamatan Cilandak (mis. *Belum Ditindaklanjuti*, *Konseling Awal*, *Rujuk FKTL*, *Pemantauan Selesai*) serta kolom yang boleh dibagikan ke sekolah.
