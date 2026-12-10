# Daftar Periksa Validasi & Otorisasi Klinis (`CLINICAL_VALIDATION_CHECKLIST.md`)

> **Batas Tanggung Jawab:** Pengembang dan auditor teknis **TIDAK** berwenang memberikan persetujuan klinis. Aktivasi algoritma `ACTIVE_PRODUCTION` pada lingkungan produksi hanya sah setelah seluruh butir di bawah ini diverifikasi dan ditandatangani oleh tenaga kesehatan berwenang di Puskesmas Kecamatan Cilandak.

## 1. Verifikasi Instrumen MMYS V.1 (Usia 7–18 Tahun — Kemenkes RI 2026)

- [ ] Salinan resmi **Buku Saku Skrining Kesehatan Jiwa pada Anak dan Remaja (Kemenkes RI, Jakarta, 2026, 32 hal. PDF — SHA-256 `48eb99044c8f93e77df891030e3b8eba51f3bbfb0fc15ebd5a8d7bdc360208cf`)** telah ditinjau oleh PJ Kesehatan Jiwa.
- [ ] Seluruh **6 butir pertanyaan inti MMYS V.1** (*Skala A* Ansietas `Q1`–`Q3` dan *Skala B* Depresi `Q4`–`Q6`, periode 14 hari / 2 minggu terakhir) pada `apps/screening/mmys_reference.py` sesuai teks verbatim halaman cetak 11 (PDF 15).
- [ ] Seluruh 8 pola biner Ansietas (`Q1`–`Q3`) dan 8 pola biner Depresi (`Q4`–`Q6`) — total **64 kombinasi** terverifikasi melalui fixture independen `tests/fixtures/SIJARA-MMYS-V1-64-kasus-uji.json` — telah dicocokkan baris demi baris terhadap tabel skoring resmi halaman cetak 12 (PDF 16).
- [ ] Pemisahan **5 indikator keselamatan tambahan lokal `Q7`–`Q11`** (*non-MMYS V.1*, `is_official_mmys_v1=False`) beserta status persetujuan terpisah (`AlgorithmVersion.supplemental_module_approved` & `ScreeningRecord.supplemental_indicators_approved`) telah ditinjau dan disetujui sesuai SOP penanganan gawat darurat jiwa Puskesmas Kecamatan Cilandak.
- [ ] Penegakan batas usia **7–18 tahun** pada tanggal pelayanan (`Participant.dob` vs `screening_date`) dengan dua mekanisme responden (**7–9 tahun diwakili orang tua/wali**; kewenangan pengasuh sesuai validasi institusi; **10–18 tahun diisi mandiri**; `<7` & `>18` di luar cakupan) telah disetujui PJ Keswa.
- [ ] Kebijakan penanganan persetujuan (`DECLINED` tanpa simpan jawaban & dikecualikan dari ekspor operasional, `PENDING`/`UNKNOWN` ditahan untuk review, `OBTAINED` wajib bukti persetujuan afirmatif yang jelas) telah disetujui secara tertulis.

## 2. Alur Aktivasi Produksi 5 Tahap & Pemisahan Kewenangan (*Separation of Duties*)

1. `REFERENCE_AVAILABLE` → `TECHNICALLY_VALIDATED`: `ADMIN` membuat/memvalidasi draft algoritma (termasuk 64 kombinasi independen MMYS V.1).
2. `CLINICAL_REVIEW_PENDING`: `ADMIN` mengajukan *clinical sign-off* setelah konfirmasi tinjauan Buku Saku Kemenkes 2026 (`handbook_reviewed=True`).
3. `CLINICALLY_APPROVED`: `PJ_KESWA` (akun berbeda dari `ADMIN`) mencatat `clinical_sign_off` disertai nomor berita acara/notulen verifikasi klinis.
4. `PRODUCTION_ACTIVATED`: `ADMIN` melakukan aktivasi `ACTIVE_PRODUCTION` secara terpisah. Sistem menolak secara teknis jika pemberi *sign-off* sama dengan pengaktif produksi atau jika aturan berubah pasca-validasi.
