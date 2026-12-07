# Daftar Periksa Validasi & Otorisasi Klinis (`CLINICAL_VALIDATION_CHECKLIST.md`)

> **Batas Tanggung Jawab:** Pengembang dan auditor teknis **TIDAK** berwenang memberikan persetujuan klinis. Aktivasi algoritma `ACTIVE_PRODUCTION` pada lingkungan produksi hanya sah setelah seluruh butir di bawah ini diverifikasi dan ditandatangani oleh tenaga kesehatan berwenang di Puskesmas Kecamatan Cilandak.

## 1. Verifikasi Instrumen MMYS 10–18 Tahun

- [ ] Salinan resmi **Buku Saku Skrining Kesehatan Jiwa Anak dan Remaja (2026)** Kementerian Kesehatan RI telah ditinjau oleh PJ Kesehatan Jiwa.
- [ ] Seluruh 11 butir pertanyaan (`Q1`–`Q11`) sesuai teks dan urutan pada pedoman resmi.
- [ ] Seluruh 8 pola biner Ansietas (`Q1`–`Q3`) dan 8 pola biner Depresi (`Q4`–`Q6`) pada `apps/screening/mmys_reference.py` telah dicocokkan baris demi baris terhadap tabel skoring resmi (khususnya pola `Ya|Ya|Tidak -> RINGAN` dan `Ya|Tidak|Ya -> BERAT`).
- [ ] Pemetaan indikator keselamatan/risiko tinggi independen `Q7`–`Q11` (`IMMEDIATE_SAFETY_REVIEW` / `CLINICAL_REVIEW_REQUIRED`) sesuai SOP penanganan gawat darurat jiwa Puskesmas Kecamatan Cilandak.
- [ ] Penegakan batas usia `10–18 tahun` pada tanggal pelayanan (`Participant.dob` vs `screening_date`) dan penahanan otomatis untuk usia di luar rentang / DOB kosong telah disetujui PJ Keswa.
- [ ] Kebijakan penanganan persetujuan (`DECLINED` tanpa simpan jawaban, `UNKNOWN` ditahan untuk review, `OBTAINED` wajib bukti persetujuan) telah disetujui secara tertulis.

## 2. Alur Aktivasi Produksi Dua Pihak (*Separation of Duties*)

1. `ADMIN` membuat/memvalidasi draft algoritma (21/21 test vector lulus) dan mengajukan *clinical sign-off* (`handbook_reviewed=True`).
2. `PJ_KESWA` (akun berbeda dari `ADMIN`) mencatat `clinical_sign_off` di sistem disertai nomor berita acara/notulen verifikasi klinis.
3. `ADMIN` melakukan aktivasi `ACTIVE_PRODUCTION` secara terpisah. Sistem menolak secara teknis jika pemberi *sign-off* sama dengan pengaktif produksi atau jika aturan berubah pasca-validasi.
