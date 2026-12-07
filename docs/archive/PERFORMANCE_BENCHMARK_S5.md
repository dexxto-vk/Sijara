# Laporan Benchmark Performa Analitik — SIJARA Tahap S5 (v0.6.0)

- **Dataset Uji:** 100% Data Sintetis (**509 peserta unik**, **609 catatan skrining**, **5 sekolah**, **5 target agregat**)
- **Lingkungan Pengukuran:** Python 3.11.2, Django 5.2.19, SQLite in-memory (`django.db.connection.queries` aktif).

---

## 1. Hasil Pengukuran Aktual

| Operasi Analitik / Pelaporan | Waktu Eksekusi | Jumlah Query SQL | Status |
|---|---:|---:|---|
| `compute_screening_coverage` (509 peserta, 609 skrining, 5 sekolah) | **9,6 ms** | **10 query** | Sangat efisien (ORM aggregate) |
| `compute_screening_analytics` (distribusi domain + cek kompatibilitas) | **11,4 ms** | **12 query** | Sangat efisien (ORM aggregate) |
| `compute_risk_analytics` (Q7–Q11 peserta unik vs catatan) | **5,8 ms** | **3 query** | Sangat efisien (`values_list` chunked) |
| `compute_case_analytics` (kasus, tindak lanjut, rujukan) | **5,3 ms** | **5 query** | Sangat efisien (ORM aggregate) |
| `compute_data_quality_metrics` | **4,0 ms** | **9 query** | Sangat efisien |
| `generate_report_run` **CSV** (600 baris) — *sebelum optimasi N+1* | 518,4 ms | 624 query | Terdeteksi N+1 pada `current_enrollment` |
| `generate_report_run` **CSV** (600 baris) — **setelah optimasi N+1** | **66,2 ms** | **16 query** | **7,8x lebih cepat (−97,4% query)** |
| `generate_report_run` **XLSX** (600 baris) — **setelah optimasi N+1** | **124,6 ms** | **15 query** | **4,2x lebih cepat (−97,6% query)** |

---

## 2. Catatan Optimasi & Kesimpulan Arsitektur

- Pengujian benchmark berhasil mendeteksi N+1 query pada `report_builder.py` saat membaca `participant.current_enrollment` di dalam loop baris; setelah diubah membaca langsung dari koleksi `prefetch_related("participant__enrollments__school")`, jumlah SQL query turun drastis dari **624 menjadi 15–16 query konstan** (tidak tumbuh linier terhadap jumlah baris).
- Dengan waktu agregasi 4–12 ms dan export 600 baris di kisaran 66–125 ms, sistem **belum memerlukan** infrastruktur tambahan seperti Celery, Redis, atau layanan BI berbayar pada skala operasional Puskesmas Kecamatan Cilandak.
