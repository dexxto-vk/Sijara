# Validasi Referensi Klinis MMYS V.1 — Buku Saku Kemenkes RI 2026

## 1. Identitas Dokumen Referensi Resmi

| Atribut | Nilai |
|---|---|
| **Judul Buku** | *Buku Saku Skrining Kesehatan Jiwa pada Anak dan Remaja* |
| **Tahun Penerbitan** | 2026 (Kata Pengantar: Jakarta, Oktober 2026) |
| **Penerbit** | Kementerian Kesehatan Republik Indonesia — Direktorat Pelayanan Kesehatan Kelompok Rentan |
| **Katalog Resmi** | https://repository.kemkes.go.id/book/1545 |
| **Nomor Klasifikasi KDT** | `618.9289 Ind B` (28 halaman isi cetak / 32 halaman berkas PDF) |
| **SHA-256 PDF Referensi** | `48eb99044c8f93e77df891030e3b8eba51f3bbfb0fc15ebd5a8d7bdc360208cf` |
| **Fixture Uji Independen** | `tests/fixtures/SIJARA-MMYS-V1-64-kasus-uji.json` (64 kombinasi pola MMYS V.1) |
| **Status Tata Kelola Klinis Saat Ini** | **`TECHNICALLY_VALIDATED`** *(menunggu **`CLINICAL_REVIEW_PENDING` → `CLINICALLY_APPROVED`** oleh PJ Keswa dan **`PRODUCTION_ACTIVATED`** secara terpisah oleh ADMIN)* |

> **Pernyataan Batas Otorisasi Klinis:** Ketersediaan buku referensi ini dan kelulusan seluruh pengujian otomatis hanya memverifikasi **kesesuaian teknis (`TECHNICALLY_VALIDATED`)**. Dokumen ini **bukan** persetujuan klinis (`CLINICALLY_APPROVED`) maupun aktivasi produksi (`PRODUCTION_ACTIVATED`).

---

## 2. Pemisahan 5 Tahap Otorisasi Klinis

| Tahap (`AlgorithmVersion.ClinicalGovernanceStage`) | Makna & Aktor Berwenang | Status pada `v1.0.0-rc.1` |
|---|---|---|
| `REFERENCE_AVAILABLE` | Buku Saku Kemenkes RI 2026 dan fixture 64 kasus tersedia & terverifikasi SHA-256 | Tercapai |
| `TECHNICALLY_VALIDATED` | Implementasi kode, redaksi, skoring 64/64, usia 7–18, dan regression test lulus otomatis | Tercapai (otomatis) |
| `CLINICAL_REVIEW_PENDING` | Diajukan oleh ADMIN setelah konfirmasi tinjauan buku saku (`handbook_reviewed=True`) | Menunggu pengajuan resmi |
| `CLINICALLY_APPROVED` | *Sign-off* klinis resmi oleh **PJ Keswa** yang berwenang | **Belum diberikan** (eksternal) |
| `PRODUCTION_ACTIVATED` | Aktivasi produksi oleh **ADMIN** (aktor berbeda dari PJ Keswa) | **Belum diaktifkan** (eksternal) |

---

## 3. Matriks Traceability Referensi Klinis (Kemenkes RI 2026 → SIJARA)

| Referensi | Hal. Cetak | Hal. PDF | Aturan yang Diperiksa | File & Fungsi Implementasi | Regression Test Terkait | Hasil Pengujian | Kesenjangan / Catatan | Status Persetujuan Klinis |
|---|---:|---:|---|---|---|---|---|---|
| **Sasaran usia** | 5 | 9 | Target skrining anak & remaja usia **7–18 tahun** (`7–9` diwakili orang tua/wali; `10–18` mandiri; `<7` & `>18` di luar cakupan) | `apps/participants/normalizers.py` (`evaluate_clinical_age_eligibility`), `apps/participants/models.py` (`ScreeningRecord.respondent_type`), `apps/screening/services.py`, `apps/imports/services/{staging,committers}.py` | `tests/test_p08_addendum_mmys_2026.py::test_addendum_age_groups_7_to_18_and_respondent_mechanisms` (uji usia 6, 7, 8, 9, 10, 11, 17, 18, 19) | **PASS** | Alur hal. 7–8 juga menyebut *pengasuh* untuk usia 7–9; kewenangan pengasuh dicatat sebagai `CAREGIVER` dan menunggu validasi kebijakan institusi | `TECHNICALLY_VALIDATED` (menunggu PJ Keswa) |
| **Alur sekolah** | 7 | 11 | Pelaksanaan di sekolah, prasyarat pendampingan Guru BK (pembinaan Puskesmas, penilaian kelayakan, kemampuan sekolah, koordinasi & rujuk kembali), minimum necessary access | `apps/cases/models.py` (`SchoolSupportAuthorization`), `apps/cases/services.py` (`authorize_school_support`, `return_school_support_to_puskesmas`), `apps/accounts/views.py` (`/guru/indikator-risiko/`), `apps/documentation/services.py` (`create_authorized_school_copy`) | `tests/test_p08_addendum_mmys_2026.py::test_addendum_wording_q7_q11_separation_longitudinal_followup_and_governance`, `tests/test_p08_2_security_and_integrity.py` | **PASS** | Guru tetap diblokir dari detail klinis internal & Q7–Q11 | `TECHNICALLY_VALIDATED` |
| **Alur FKTP** | 8 | 12 | Alur FKTP (edukasi Paket 1/2, pemeriksaan dokter/psikolog klinis, tata laksana sesuai standar, rujukan FKTL bila ada penyulit) | `apps/documentation/models.py` (`FollowUpRecord.ActivityType`), `apps/cases/models.py` (`ReferralRecord.FacilityTier`), `apps/cases/services.py` | `tests/test_p08_addendum_mmys_2026.py`, `tests/test_p04_s4_cases.py` | **PASS** | Tidak ada diagnosis/resep/rujukan final otomatis; seluruh keputusan klinis oleh tenaga berwenang | `TECHNICALLY_VALIDATED` |
| **Pertanyaan MMYS** | 11 | 15 | 6 pertanyaan inti MMYS V.1 verbatim (Skala A Ansietas Q1–Q3, Skala B Depresi Q4–Q6), pilihan Ya/Tidak, periode 14 hari (2 minggu terakhir), seluruh 6 item wajib dijawab | `apps/screening/mmys_reference.py` (`MMYS_V1_CORE_QUESTIONS`, `MMYS_V1_REFERENCE_META`), `templates/screening/results.html`, `apps/screening/views.py` | `tests/test_p08_addendum_mmys_2026.py::test_addendum_wording_q7_q11_separation_longitudinal_followup_and_governance` | **PASS** | Kode instrumen `MMYS_10_18` dipertahankan untuk kompatibilitas riwayat DB dengan label & rentang usia diperbarui ke `7–18 tahun` | `TECHNICALLY_VALIDATED` |
| **Skoring MMYS** | 12 | 16 | Tabel pola biner 8 pola per domain (`TTT`/`TYT`→`NORMAL`, `TTY`/`YTT`/`TYY`/`YYT`→`RINGAN`, `YTY`/`YYY`→`BERAT`), 64 kombinasi silang Q1–Q3 × Q4–Q6, terminologi 3 interpretasi non-diagnostik | `apps/screening/mmys_reference.py` (`MMYS_10_18_SCORING_RULES`, `MMYS_INTERPRETATION_CATEGORIES`), `apps/screening/services.py` (`evaluate_answers_against_rules`, `score_screening_record`) | `tests/test_p08_addendum_mmys_2026.py::test_addendum_64_combinations_across_all_pipelines_and_edge_inputs` (pure, manual+DB, import, bulk commit, worker, recalc, dashboard, CSV/XLSX/PDF) | **PASS (64/64 di seluruh jalur)** | Kode internal `NORMAL`/`RINGAN`/`BERAT` dipertahankan untuk kompatibilitas; teks interpretasi sesuai hal. 12 | `TECHNICALLY_VALIDATED` |
| **Persiapan dan kerahasiaan** | 13 | 17 | Edukasi sebelum skrining, asas kerahasiaan, penegasan BUKAN untuk mendiagnosis, periode 2 minggu terakhir | `apps/screening/mmys_reference.py` (`MMYS_NON_DIAGNOSTIC_DISCLAIMER`), `templates/screening/results.html`, `apps/core/middleware.py` (`Cache-Control: no-store, private`) | `tests/test_p08_addendum_mmys_2026.py`, `tests/test_p08_2_security_and_integrity.py` | **PASS** | Persetujuan (*consent*) dipisahkan dari jenis responden; `DECLINED` menyensor Q1–Q11 sejak staging | `TECHNICALLY_VALIDATED` |
| **Skrining tambahan** | 14 | 18 | Skrining tambahan **ASSIST** (NAPZA, 8 pertanyaan wawancara petugas) & **SDQ** (versi cetak perilaku/emosional) sesuai indikasi | `apps/screening/services.py` (`ensure_default_mmys_instrument` — stub inaktif `ASSIST` & `SDQ`), `apps/participants/forms.py` | `tests/test_p08_addendum_mmys_2026.py` | **PASS (stub arsitektur siap)** | **Backlog:** algoritma klinis ASSIST & SDQ sengaja **tidak** diaktifkan sebelum sumber instrumen lengkap & persetujuan klinis tersedia | `REFERENCE_AVAILABLE` (Backlog) |
| **Edukasi Paket I** | 18–20 | 22–24 | Edukasi Kesehatan Jiwa Paket I untuk hasil *Tidak menunjukkan kemungkinan gejala* | `apps/documentation/models.py` (`FollowUpRecord.ActivityType.EDUKASI_PAKET_1`, `ExecutionStatus`, `executor_name`) | `tests/test_p08_addendum_mmys_2026.py` | **PASS** | Dapat dicatat oleh petugas dengan tanggal, pelaksana, status, dan jadwal evaluasi | `TECHNICALLY_VALIDATED` |
| **Edukasi Paket II** | 21–23 | 25–27 | Edukasi Kesehatan Jiwa Paket II (termasuk *self-help*, relaksasi, *grounding*, P3LP, sistem dukungan, edukasi rujukan) | `apps/documentation/models.py` (`FollowUpRecord.ActivityType.EDUKASI_PAKET_2`) | `tests/test_p08_addendum_mmys_2026.py` | **PASS** | Terdokumentasi sebagai tindakan terstruktur pada kasus | `TECHNICALLY_VALIDATED` |
| **Konseling awal** | 24 | 28 | Konseling awal suportif sebelum pemeriksaan oleh perawat/psikolog klinis/dokter; rujukan langsung ke dokter bila ada pikiran/perilaku membahayakan diri | `apps/documentation/models.py` (`FollowUpRecord.ActivityType.INITIAL_COUNSELING`) | `tests/test_p08_addendum_mmys_2026.py` | **PASS** | Mendukung pencatatan hasil, petugas pelaksana, dan rencana kontrol | `TECHNICALLY_VALIDATED` |
| **Pemeriksaan lanjutan** | 25 | 29 | Pemeriksaan kesehatan jiwa, penegakan diagnosis, tata laksana oleh psikolog klinis/dokter, skrining ulang pasca 1 bulan bila perlu | `apps/documentation/models.py` (`CLINICAL_EXAMINATION`, `RESCREENING_SCHEDULED`), `apps/participants/models.py` (`screening_purpose`, `rescreening_reason`), `apps/analytics/services.py` (`get_longitudinal_screening_metrics`) | `tests/test_p08_addendum_mmys_2026.py` | **PASS** | Mendukung >1 skrining per tahun tanpa dianggap duplikasi peserta; metrik peserta unik vs kejadian skrining vs skrining ulang terpisah | `TECHNICALLY_VALIDATED` |
| **Kegawatdaruratan dan rujukan** | 26 | 30 | Tanda kegawatdaruratan (*suicidality*, melukai orang lain, gaduh gelisah/psikosis, tidak mau makan/minum) → rujuk segera ke IGD RS / FKTL; pertimbangan rujukan langsung FKTP | `apps/documentation/models.py` (`EMERGENCY_HANDLING`, `REFERRAL_FKTP`, `REFERRAL_FKTL`), `apps/cases/models.py` (`ReferralRecord.FacilityTier`: `FKTP`, `FKTL`, `IGD_RS`, `RETURN_TO_PUSKESMAS`) | `tests/test_p08_addendum_mmys_2026.py` | **PASS** | Kondisi darurat tidak ditunda oleh jadwal rutin aplikasi; keputusan rujukan klinis tetap oleh tenaga berwenang | `TECHNICALLY_VALIDATED` |

---

## 4. Dokumentasi Aturan Lokal SIJARA di Luar Buku Saku Kemenkes 2026

Aturan berikut merupakan ekstensi lokal Puskesmas Kecamatan Cilandak dan **tidak diklaim sebagai bagian resmi dari 6 pertanyaan MMYS V.1**:

1. **Indikator Keselamatan Tambahan Q7–Q11 (`SIJARA_LOCAL_SUPPLEMENTAL`):**
   - `Q7` (penggunaan zat), `Q8` (ide bunuh diri), `Q9` (percobaan bunuh diri), `Q10` (menyakiti diri), `Q11` (halusinasi auditorik).
   - **Pemisahan Teknis & Konseptual:** Ditandai `is_official_mmys_v1=False` di `apps/screening/mmys_reference.py`, dipisahkan pada UI (`Bagian B — Non-MMYS V.1`), memiliki status kelengkapan tersendiri (`ScreeningResult.supplemental_completion_status`: `NOT_RECORDED` / `PARTIAL` / `COMPLETE` / `INVALID`), jawaban kosong **tidak pernah** diubah menjadi `"Tidak"`, **tidak mengubah** kategori ansietas/depresi MMYS, dan memiliki bendera persetujuan klinis terpisah (`AlgorithmVersion.supplemental_module_approved` & `ScreeningRecord.supplemental_indicators_approved`).
2. **Kewenangan Pengasuh (*Caregiver*) untuk Usia 7–9 Tahun:**
   - Halaman cetak 11 menyebut *orang tua/wali*, sedangkan diagram alur halaman cetak 7–8 juga menyebut *pengasuh*. SIJARA menyediakan opsi `CAREGIVER` terpisah dari `PARENT_GUARDIAN` agar dapat diaudit dan dibatasi/disahkan sesuai kebijakan institusi Puskesmas Kecamatan Cilandak.
3. **Rentang Usia BNBA (`7-14` dan `15-18`) & Status Teknis `COMPLETE`/`INCOMPLETE`/`INVALID`:**
   - Digunakan untuk pelaporan administratif lokal dan kontrol kualitas data; tidak menggantikan validasi usia klinis eksak pada tanggal skrining (`7–9` perwakilan vs `10–18` mandiri).
4. **Instrumen Tambahan (`ASSIST`, `SDQ`, `PHQ_4`, `SRQ_20`) — Backlog:**
   - Disiapkan sebagai stub `Instrument` berstatus `is_active=False` agar arsitektur multi-instrumen tetap bersih tanpa mencampur skor MMYS dengan instrumen lain dan tanpa mengaktifkan algoritma yang belum disetujui.
