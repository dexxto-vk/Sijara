# Rencana Tanggap Insiden Keamanan & Pelindungan Data Pribadi (`INCIDENT_RESPONSE_PLAN.md`)

Mengacu pada **UU No. 27 Tahun 2022 tentang Pelindungan Data Pribadi (Pasal 46)** dan **UU No. 17 Tahun 2023 tentang Kesehatan**.

## 1. Klasifikasi Insiden

- **SEV-1 (Kritis):** Dugaan kebocoran data peserta (NIK/skrining/kasus), kompromi akun `ADMIN`/`PJ_KESWA`, kompromi kunci enkripsi, atau kegagalan integritas `deletion_ledger.jsonl` (HMAC/chain rusak).
- **SEV-2 (Tinggi):** Layanan web/database tidak dapat diakses, kegagalan backup berturut-turut, atau percobaan akses lintas sekolah/ekspor ilegal yang berulang.
- **SEV-3 (Sedang):** Kegagalan *import worker*, *queue backlog* tinggi, atau ruang disk > 85%.

## 2. Alur Respons Cepat (Deteksi → Isolasi → Investigasi → Pemulihan → Notifikasi)

1. **Deteksi & Isolasi (< 1 jam):**
   - Cabut akses akun terkompromi (`is_active=False`, naikkan `session_version`, reset MFA via `/mfa/reset/<id>/`).
   - Jika kunci terkompromi, segera jalankan rotasi darurat (`docs/KEY_ROTATION_RUNBOOK.md`).
   - Jika `deletion_ledger` rusak, **hentikan seluruh operasi purge & maintenance** dan simpan salinan forensik read-only.
2. **Investigasi Forensik:**
   - Periksa `AuditEvent` (*append-only*), `LifecycleEvent`, log akses *reverse proxy*, dan `worker_heartbeat.json`.
   - Catat rentang waktu, jumlah subjek data terdampak, kategori data (NIK/kesehatan jiwa anak), dan penyebab akar.
3. **Kewajiban Pemberitahuan Tertulis ≤ 3 x 24 Jam (Pasal 46 UU PDP):**
   - Kepala Puskesmas & Pejabat Pelindungan Data Pribadi (PPDP/DPO) wajib menyampaikan pemberitahuan tertulis paling lambat **3 x 24 jam** sejak insiden diketahui kepada subjek data (orang tua/wali siswa) dan lembaga pengawas PDP/Dinas Kesehatan, memuat: (a) data pribadi yang terungkap, (b) kapan dan bagaimana terungkap, serta (c) upaya penanganan dan pemulihan.
4. **Pasca-Insiden:** Lakukan *post-mortem* terdokumentasi dan perbarui kontrol pencegahan sebelum layanan dibuka kembali penuh.
