# Daftar Periksa Kesiapan Produksi (Production Readiness Checklist) — SIJARA v0.7.0

Dokumen ini menjadi gerbang verifikasi wajib sebelum SIJARA dipindahkan dari lingkungan simulasi (data sintetis) ke lingkungan produksi (data nyata peserta didik Puskesmas Kecamatan Cilandak).

---

## 1. Infrastruktur & Basis Data

- [ ] **PostgreSQL 16 Aktif & Terverifikasi:** Lingkungan produksi menjalankan PostgreSQL 16 (bukan SQLite). Seluruh migrasi (`python .\manage.py migrate`) dan suite uji otomatis (`python -m pytest -vv`) telah dijalankan ulang dan lulus 100% langsung di atas PostgreSQL 16.
- [ ] **Penyimpanan Privat Terisolasi:** `PRIVATE_STORAGE_ROOT` mengarah ke direktori lokal/volume terenkripsi di luar `STATIC_ROOT`/`MEDIA_ROOT` yang tidak dapat diakses langsung oleh web server (Nginx/Caddy).
- [ ] **HTTPS & Pengaturan Keamanan Django:** `DEBUG=False`, `ALLOWED_HOSTS` ketat, `CSRF_TRUSTED_ORIGINS` terkonfigurasi, `SECURE_SSL_REDIRECT=True`, `SESSION_COOKIE_SECURE=True`, `CSRF_COOKIE_SECURE=True`, dan `python .\manage.py check --deploy` bebas peringatan kritis.

---

## 2. Manajemen Kunci Kriptografi

- [ ] **`SECRET_KEY` Produksi Unik:** Dihasilkan acak berentropi tinggi dan tidak pernah masuk repositori Git.
- [ ] **`NIK_ENCRYPTION_KEY` Produksi:** Kunci khusus enkripsi kolom NIK aktif dan disimpan di *secret manager* terpisah.
- [ ] **`ARCHIVE_ENCRYPTION_KEY` Terpisah:** Kunci 32-byte khusus AES-256-GCM arsip S6 dikonfigurasi dengan nilai yang **berbeda** dari `NIK_ENCRYPTION_KEY`, lengkap dengan `ARCHIVE_ENCRYPTION_KEY_ID` (mis. `prod-v1`).
- [ ] **Prosedur Rotasi Kunci Teruji:** Simulasi rotasi `ARCHIVE_ENCRYPTION_KEY` menggunakan `ARCHIVE_ENCRYPTION_KEY_PREVIOUS` telah diuji di lingkungan staging.

---

## 3. Tata Kelola Klinis (S3 — MMYS 10–18)

- [ ] **Tinjauan Buku Pedoman Skrining 2026:** Referensi skoring MMYS 10–18 dan indikator risiko Q7–Q11 telah diverifikasi terhadap pedoman resmi terbaru.
- [ ] **Sign-off Klinis PJ Keswa:** PJ Keswa telah memberikan *sign-off* klinis terdokumentasi untuk menggeser status algoritma dari `ACTIVE_SIMULATION` → `PENDING_CLINICAL_SIGN_OFF` → `ACTIVE_PRODUCTION`.
- [ ] **Penghapusan Data Sintetis:** Seluruh data uji sintetis telah dibersihkan sehingga basis data produksi dimulai dari kondisi kosong dan bersih.

---

## 4. Tata Kelola Retensi, Arsip & Purge (S6)

- [ ] **Persetujuan Formal Kebijakan Retensi:** Pimpinan Puskesmas Kecamatan Cilandak & tim tata kelola data telah menyetujui kebijakan retensi 2 tahun kalender, durasi retensi file laporan (7 hari sensitif / 90 hari non-sensitif), serta syarat pengarsipan kasus *unresolved*.
- [ ] **Kunci Production Purge Terverifikasi:** `RetentionPolicy.production_purge_approved` tetap `False` saat go-live awal dan hanya diubah menjadi `True` setelah persetujuan formal terdokumentasi sebelum siklus rollover tahunan pertama.
- [ ] **Uji Dry-Run & Ekspor Pra-Purge:** Administrator telah menguji alur *Export → SHA-256 Verification → Dry-Run Preview* di staging.
- [ ] **SOP Backup & Rekonsiliasi `DeletionManifest`:** Tim infrastruktur telah mengonfigurasi jadwal backup PostgreSQL + `PRIVATE_STORAGE_ROOT`, menetapkan masa berlaku backup, dan memahami SOP rekonsiliasi `DeletionManifest` (`docs/BACKUP_AND_RESTORE_GOVERNANCE.md`).

---

## 5. Operasional, Privasi & Pelatihan Pengguna

- [ ] **Verifikasi RBAC 4 Peran:** Akun `ADMIN`, `PJ_KESWA`, `NAKES`, dan `GURU` telah diuji pembatasannya (termasuk `n < 5` + complementary suppression untuk `GURU` dan blokir HTTP 403 untuk ekspor sensitif & modul `/retensi/`).
- [ ] **Aset Statis Offline:** Chart.js 4.4.7 lokal (`static/vendor/chartjs/chart.umd.min.js`) dan seluruh stylesheet terverifikasi dimuat tanpa ketergantungan CDN eksternal.
- [ ] **Pelatihan Staf Puskesmas & Guru UKS:** Pengguna telah dilatih alur impor data, tindak lanjut kasus, ekspor standar vs sensitif, dan penanganan arsip.
