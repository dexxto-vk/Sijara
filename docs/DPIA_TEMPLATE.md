# Template Penilaian Dampak Pelindungan Data Pribadi / DPIA (`DPIA_TEMPLATE.md`)

**Dasar Hukum:** UU No. 27 Tahun 2022 tentang Pelindungan Data Pribadi (Pasal 4 ayat (2) Data Pribadi Spesifik Kesehatan, Pasal 25 Data Pribadi Anak, Pasal 34 Wajib DPIA, Pasal 46 Notifikasi Insiden 3x24 Jam, Pasal 53 Penunjukan PPDP/DPO) · UU No. 17 Tahun 2023 tentang Kesehatan · Permenkes No. 24 Tahun 2022 tentang Rekam Medis.

> **Status Dokumen:** Template kerja untuk dilengkapi dan disahkan oleh **Kepala Puskesmas Kecamatan Cilandak**, **PJ Kesehatan Jiwa**, dan **Pejabat Pelindungan Data Pribadi (PPDP)** sebelum pemrosesan data peserta asli.

## 1. Identitas Pengendali Data & Ruang Lingkup
- **Pengendali Data Pribadi:** Puskesmas Kecamatan Cilandak (Dinas Kesehatan Provinsi DKI Jakarta)
- **Sistem:** SIJARA (`v1.0.0-rc.1`)
- **Subjek Data:** Peserta didik usia 10–18 tahun (kategori Data Pribadi Anak)
- **Kategori Data Pribadi Spesifik:** Data skrining kesehatan jiwa (MMYS Q1–Q11), tindak lanjut kasus klinis, rujukan, lampiran medis, dan NIK (terenkripsi AES-256-GCM).

## 2. Dasar Pemrosesan & Persetujuan Orang Tua / Wali
- [ ] Penetapan dasar pemrosesan yang sah sesuai Pasal 20 & Pasal 25 UU PDP (persetujuan eksplisit orang tua/wali dan/atau pelaksanaan tugas pelayanan kesehatan masyarakat sesuai peraturan perundang-undangan).
- [ ] Formulir *informed consent* orang tua/wali dan mekanisme pencatatan `OBTAINED` / `DECLINED` telah disahkan.

## 3. Penilaian Risiko & Mitigasi Teknis yang Tersedia di SIJARA
| Risiko | Mitigasi Teknis di SIJARA | Keputusan Institusi yang Masih Diperlukan |
|---|---|---|
| Kebocoran NIK / lampiran klinis | Enkripsi AES-256-GCM (`v2`, `SIJARA_DOC_V1`, `SIJARA_ARC_V1`, `SIJARA_BKP_V1`) + 4 kunci independen | Penunjukan penanggung jawab Secret Manager & brankas kunci |
| Identifikasi ulang siswa oleh sekolah | Isolasi sekolah, `n < 5` + complementary suppression, `/guru/indikator-risiko/` terbatas pada `SchoolCopy` resmi | Pengesahan SOP koordinasi Guru BK ↔ Puskesmas |
| Penghapusan terlalu dini vs RME 25 tahun | `production_purge_approved=False` terkunci default + `LegalHold` + `DeletionManifest` | Ketetapan resmi klasifikasi RME & masa retensi 25 tahun (Permenkes 24/2022) |
| Integrasi pihak ketiga (Google Forms) | **Ditunda** dari rilis `v1.0.0-rc.1` (hanya impor spreadsheet terkontrol) | Kajian transfer/penyimpanan data Google Workspace sebelum fase berikutnya |

## 4. Lembar Pengesahan Institusi (Kosong — Diisi Resmi oleh Pimpinan)
- Kepala Puskesmas Kecamatan Cilandak: `[Belum ditandatangani]`
- Pejabat Pelindungan Data Pribadi (PPDP): `[Belum ditandatangani]`
- Penanggung Jawab Kesehatan Jiwa (PJ Keswa): `[Belum ditandatangani]`
