#!/usr/bin/env python3
"""Strict, allowlist-guarded deterministic synthetic benchmark CLI for SIJARA P07.2 (v0.8.2).

Safety guarantees:
- NEVER relies on database-name substring matching alone.
- Verifies (engine, host, name) against explicit settings.BENCHMARK_ALLOWED_DATABASES allowlist.
- Rejects PRODUCTION, STAGING, or unrecognized environments (fail-closed).
- Requires explicit --authorize-benchmark AND explicit --run-id flags.
- NEVER runs destructive cleanup unless --confirm-cleanup is explicitly passed.
- Prints target database identity before any destructive action.
- Separates Python tracemalloc peak, psutil Process RSS, ORM/function latency, DB query time,
  full HTTP request latency, and actual CSV & XLSX export generation time/size/memory.
"""
import argparse
import csv
import datetime
import io
import json
import os
import statistics
import sys
import time
import tracemalloc
from pathlib import Path

import openpyxl
import psutil

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.test")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.db import connection  # noqa: E402
from django.test import Client  # noqa: E402
from django.test.utils import CaptureQueriesContext  # noqa: E402

from apps.accounts.models import User  # noqa: E402
from apps.analytics.aggregations import compute_screening_analytics  # noqa: E402
from apps.participants.models import (  # noqa: E402
    Enrollment,
    Participant,
    ReportingPeriod,
    ScreeningRecord,
)
from apps.participants.normalizers import normalize_name  # noqa: E402
from apps.participants.security import encrypt_nik, hash_nik  # noqa: E402
from apps.schools.models import School  # noqa: E402

BLOCKED_ENVIRONMENTS = {"PRODUCTION", "STAGING"}
ALLOWED_BENCHMARK_ENVIRONMENTS = {"TEST", "LOCAL", "SIMULATION"}


def assert_isolated_benchmark_environment(*, authorized: bool, run_id: str) -> dict:
    """Fail-closed allowlist guard verifying environment, engine, host, DB name, authorization, and Run ID."""
    if not authorized:
        raise RuntimeError(
            "Benchmark diblokir: wajib menyertakan flag eksplisit --authorize-benchmark "
            "untuk mengonfirmasi eksekusi pada database benchmark yang terdaftar."
        )

    cleaned_run_id = (run_id or "").strip()
    if not cleaned_run_id or len(cleaned_run_id) < 3 or len(cleaned_run_id) > 10:
        raise RuntimeError(
            "Benchmark diblokir: wajib menyertakan --run-id eksplisit (3-10 karakter alfanumerik) "
            "agar seluruh catatan sintetis tertandai unik."
        )

    env = (getattr(settings, "SIJARA_ENVIRONMENT", "") or "").strip().upper()
    if env in BLOCKED_ENVIRONMENTS or env not in ALLOWED_BENCHMARK_ENVIRONMENTS:
        raise RuntimeError(
            f"Benchmark diblokir (fail-closed): SIJARA_ENVIRONMENT='{env}' tidak diizinkan untuk benchmark sintetis."
        )

    db_cfg = settings.DATABASES.get("default", {})
    engine = connection.vendor
    db_host = str(db_cfg.get("HOST", "") or "").strip()
    db_name = str(db_cfg.get("NAME", "") or "").strip()

    allowlist = getattr(settings, "BENCHMARK_ALLOWED_DATABASES", []) or []
    matched = False
    for entry in allowlist:
        if (
            str(entry.get("engine", "")).strip() == engine
            and str(entry.get("host", "")).strip() == db_host
            and str(entry.get("name", "")).strip() == db_name
        ):
            matched = True
            break

    if not matched:
        raise RuntimeError(
            f"Benchmark diblokir (fail-closed): target database (engine='{engine}', host='{db_host}', "
            f"name='{db_name}') TIDAK terdaftar pada BENCHMARK_ALLOWED_DATABASES."
        )

    return {
        "environment": env,
        "engine": engine,
        "database_host": db_host or "local",
        "database_name": db_name,
        "run_id": cleaned_run_id,
    }


def percentile(samples: list[float], pct: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


def measure_op(fn, iterations: int = 5) -> dict:
    latencies_ms = []
    db_times_ms = []
    q_counts = []
    for _ in range(iterations):
        with CaptureQueriesContext(connection) as ctx:
            t0 = time.perf_counter()
            fn()
            elapsed = (time.perf_counter() - t0) * 1000.0
        latencies_ms.append(elapsed)
        q_counts.append(len(ctx))
        db_ms = sum(float(q.get("time", 0.0)) * 1000.0 for q in ctx)
        db_times_ms.append(db_ms)
    return {
        "p50_ms": percentile(latencies_ms, 50),
        "p95_ms": percentile(latencies_ms, 95),
        "p99_ms": percentile(latencies_ms, 99),
        "db_query_p50_ms": percentile(db_times_ms, 50),
        "avg_queries": round(statistics.mean(q_counts), 1),
    }


def make_scale_run_id(base_run_id: str, scale_index: int, total_scales: int = 1) -> str:
    """Derive collision-free benchmark run_id preserving the full validated run_id (never truncating to 5 chars)."""
    cleaned = (base_run_id or "").strip()
    if total_scales <= 1:
        return cleaned
    return f"{cleaned}S{scale_index}"


def cleanup_run_records(run_id: str, *, confirm_cleanup: bool = False) -> dict:
    """Delete ONLY synthetic records tagged with this specific run_id; requires explicit confirm_cleanup=True."""
    if not confirm_cleanup:
        raise RuntimeError(
            "Cleanup diblokir (fail-closed): penghapusan catatan benchmark wajib menyertakan --confirm-cleanup."
        )
    if not (run_id or "").strip():
        raise RuntimeError("Cleanup diblokir: run_id tidak boleh kosong.")

    prefix_p = f"SJR-{run_id}-"
    prefix_s = f"SCR-{run_id}-"
    deleted_scr, _ = ScreeningRecord.objects.filter(screening_code__startswith=prefix_s).delete()
    tagged_p_ids = list(Participant.objects.filter(sijara_id__startswith=prefix_p).values_list("id", flat=True))
    deleted_enr, _ = Enrollment.objects.filter(participant_id__in=tagged_p_ids).delete()
    deleted_p, _ = Participant.objects.filter(id__in=tagged_p_ids).delete()
    return {
        "run_id": run_id,
        "deleted_screenings": deleted_scr,
        "deleted_enrollments": deleted_enr,
        "deleted_participants": deleted_p,
    }


def measure_real_exports(prefix_s: str, row_limit: int = 1000) -> dict:
    """Measure actual CSV and XLSX file generation time, output size, and memory separately."""
    rows = list(
        ScreeningRecord.objects.filter(screening_code__startswith=prefix_s)
        .select_related("participant", "school")
        .values_list("screening_code", "screening_date", "participant__sijara_id", "school__name")[:row_limit]
    )

    # 1. Actual CSV export
    tracemalloc.start()
    t0 = time.perf_counter()
    csv_buf = io.StringIO()
    writer = csv.writer(csv_buf)
    writer.writerow(["screening_code", "screening_date", "sijara_id", "school_name"])
    for r in rows:
        writer.writerow([r[0], r[1].isoformat() if r[1] else "", r[2], r[3]])
    csv_bytes = csv_buf.getvalue().encode("utf-8")
    csv_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    _, csv_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    # 2. Actual XLSX export
    tracemalloc.start()
    t1 = time.perf_counter()
    wb = openpyxl.Workbook(write_only=True)
    ws = wb.create_sheet("Screening")
    ws.append(["screening_code", "screening_date", "sijara_id", "school_name"])
    for r in rows:
        ws.append([r[0], r[1].isoformat() if r[1] else "", r[2], r[3]])
    xlsx_buf = io.BytesIO()
    wb.save(xlsx_buf)
    xlsx_bytes = xlsx_buf.getvalue()
    xlsx_ms = round((time.perf_counter() - t1) * 1000.0, 2)
    _, xlsx_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    return {
        "exported_row_count": len(rows),
        "csv": {
            "generation_ms": csv_ms,
            "output_bytes": len(csv_bytes),
            "tracemalloc_peak_mb": round(csv_peak / (1024 * 1024), 3),
        },
        "xlsx": {
            "generation_ms": xlsx_ms,
            "output_bytes": len(xlsx_bytes),
            "tracemalloc_peak_mb": round(xlsx_peak / (1024 * 1024), 3),
        },
    }


def run_scale(
    num_participants: int,
    encounters_per_participant: int,
    admin: User,
    schools: list[School],
    period: ReportingPeriod,
    run_id: str,
    confirm_cleanup: bool,
) -> dict:
    proc = psutil.Process(os.getpid())
    rss_before_mb = round(proc.memory_info().rss / (1024 * 1024), 2)
    tracemalloc.start()
    t_seed_start = time.perf_counter()

    base_dob = datetime.date(2011, 1, 1)
    sample_enc_nik = encrypt_nik("3174011000000001")
    prefix_p = f"SJR-{run_id}-"
    prefix_s = f"SCR-{run_id}-"

    if Participant.objects.filter(sijara_id__startswith=prefix_p).exists():
        raise RuntimeError(
            f"Run ID '{run_id}' sudah ada di database. Gunakan --run-id baru yang unik atau jalankan cleanup eksplisit."
        )

    participants = []
    for i in range(num_participants):
        nik = f"317401{1000000000 + i}"
        fname = f"Siswa Sintetis {run_id} {i:06d}"
        participants.append(
            Participant(
                sijara_id=f"{prefix_p}{i:06d}",
                full_name=fname,
                normalized_name=normalize_name(fname),
                nik_status=Participant.NikStatus.ADA,
                nik_encrypted=sample_enc_nik,
                nik_hash=hash_nik(f"{run_id}-{nik}"),
                dob=base_dob + datetime.timedelta(days=(i % 1000)),
                age_years=14,
                sex="L" if i % 2 == 0 else "P",
                kelurahan="Cilandak Barat" if i % 2 == 0 else "Pondok Labu",
                kecamatan="Cilandak",
            )
        )
        if len(participants) >= 5000:
            Participant.objects.bulk_create(participants, batch_size=2000)
            participants.clear()
    if participants:
        Participant.objects.bulk_create(participants, batch_size=2000)

    p_rows = list(
        Participant.objects.filter(sijara_id__startswith=prefix_p)
        .order_by("sijara_id")
        .values_list("id", flat=True)
    )
    enrollments = []
    for idx, pid in enumerate(p_rows):
        enrollments.append(
            Enrollment(
                participant_id=pid,
                school=schools[idx % len(schools)],
                grade=7 + (idx % 3),
                school_year="2026/2027",
                is_current=True,
            )
        )
        if len(enrollments) >= 5000:
            Enrollment.objects.bulk_create(enrollments, batch_size=2000)
            enrollments.clear()
    if enrollments:
        Enrollment.objects.bulk_create(enrollments, batch_size=2000)

    total_encounters = num_participants * encounters_per_participant
    scr_batch = []
    scr_count = 0
    for idx, pid in enumerate(p_rows):
        sch = schools[idx % len(schools)]
        for e in range(encounters_per_participant):
            scr_count += 1
            scr_batch.append(
                ScreeningRecord(
                    screening_code=f"{prefix_s}{scr_count:07d}",
                    participant_id=pid,
                    school=sch,
                    period=period,
                    screening_date=datetime.date(2026, 1 + (e % 6), 1 + (idx % 25)),
                    consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
                    raw_responses={"q1": "Tidak", "q2": "Ya", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
                    created_by=admin,
                )
            )
            if len(scr_batch) >= 5000:
                ScreeningRecord.objects.bulk_create(scr_batch, batch_size=2000)
                scr_batch.clear()
    if scr_batch:
        ScreeningRecord.objects.bulk_create(scr_batch, batch_size=2000)

    seed_sec = round(time.perf_counter() - t_seed_start, 3)
    throughput = round(total_encounters / max(seed_sec, 0.001), 1)

    # 1. Function / ORM-level latency
    search_metrics = measure_op(
        lambda: list(
            Participant.objects.filter(
                sijara_id__startswith=prefix_p, normalized_name__icontains="000500"
            ).only("id", "sijara_id", "full_name")[:25]
        )
    )
    dashboard_fn_metrics = measure_op(
        lambda: compute_screening_analytics(user=admin, year="2026"),
        iterations=5,
    )

    # 2. Full HTTP request-cycle latency (middleware + auth + view + template rendering)
    http_client = Client()
    http_client.force_login(admin)
    http_healthz_metrics = measure_op(lambda: http_client.get("/healthz/", HTTP_HOST="127.0.0.1"), iterations=5)
    http_dashboard_metrics = measure_op(
        lambda: http_client.get("/analitik/dashboard/", HTTP_HOST="127.0.0.1"), iterations=5
    )

    _, peak_tracemalloc_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    # 3. Real CSV & XLSX export benchmark (separate tracemalloc)
    export_metrics = measure_real_exports(prefix_s, row_limit=1000)
    rss_peak_mb = round(proc.memory_info().rss / (1024 * 1024), 2)

    cleanup_summary = (
        cleanup_run_records(run_id, confirm_cleanup=True) if confirm_cleanup else {"skipped": True}
    )

    return {
        "run_id": run_id,
        "participants": num_participants,
        "encounters": total_encounters,
        "seed_seconds": seed_sec,
        "insert_throughput_rows_per_sec": throughput,
        "memory_metrics": {
            "python_tracemalloc_peak_mb": round(peak_tracemalloc_bytes / (1024 * 1024), 2),
            "process_rss_before_mb": rss_before_mb,
            "process_rss_after_mb": rss_peak_mb,
        },
        "function_latency": {
            "participant_search": search_metrics,
            "dashboard_analytics_fn": dashboard_fn_metrics,
        },
        "http_request_latency": {
            "healthz_get": http_healthz_metrics,
            "analytics_dashboard_get": http_dashboard_metrics,
        },
        "real_export_metrics": export_metrics,
        "cleanup": cleanup_summary,
    }


def main():
    parser = argparse.ArgumentParser(description="SIJARA P07.2 Allowlist-Guarded Isolated Synthetic Benchmark")
    parser.add_argument("--scales", nargs="+", type=int, default=[1000, 10000, 50000])
    parser.add_argument("--encounters-per-participant", type=int, default=2)
    parser.add_argument("--run-id", type=str, required=True, help="Wajib diisi: ID unik run benchmark (3-10 karakter).")
    parser.add_argument("--authorize-benchmark", action="store_true", help="Wajib diisi untuk eksekusi pada DB terdaftar.")
    parser.add_argument("--dry-run", action="store_true", help="Validasi allowlist dan tampilkan rencana tanpa mengubah database.")
    parser.add_argument("--confirm-cleanup", action="store_true", help="Hapus HANYA catatan sintetis ber-tag run-id setelah selesai.")
    args = parser.parse_args()

    guard_info = assert_isolated_benchmark_environment(
        authorized=args.authorize_benchmark,
        run_id=args.run_id,
    )

    # Always print target database identity to stderr before any action
    print(
        f"[BENCHMARK TARGET] env={guard_info['environment']} engine={guard_info['engine']} "
        f"host={guard_info['database_host']} db={guard_info['database_name']} run_id={guard_info['run_id']}",
        file=sys.stderr,
    )

    if args.dry_run:
        print(
            json.dumps(
                {
                    "dry_run": True,
                    "guard": guard_info,
                    "scales": args.scales,
                    "encounters_per_participant": args.encounters_per_participant,
                    "confirm_cleanup": args.confirm_cleanup,
                    "note": "Dry-run valid. Tidak ada data yang ditulis atau dihapus.",
                },
                indent=2,
            )
        )
        return

    from django.core.management import call_command

    call_command("migrate", verbosity=0)

    admin, _ = User.objects.get_or_create(
        email="benchmark@sijara.local",
        defaults={
            "full_name": "Benchmark Runner",
            "role": User.Role.ADMIN,
            "approval_status": User.ApprovalStatus.APPROVED,
            "is_active": True,
            "is_staff": True,
            "is_superuser": True,
        },
    )
    period, _ = ReportingPeriod.objects.get_or_create(
        code="BM-2026",
        defaults={
            "year": 2026,
            "label": "Benchmark 2026",
            "start_date": datetime.date(2026, 1, 1),
            "end_date": datetime.date(2026, 12, 31),
        },
    )
    schools = []
    for idx in range(5):
        s, _ = School.objects.get_or_create(
            npsn=f"2010880{idx}",
            defaults={"name": f"SMPN Benchmark {idx + 1}", "kelurahan": "Cilandak Barat"},
        )
        schools.append(s)

    results = {
        "guard": guard_info,
        "engine": connection.vendor,
        "timestamp_utc": datetime.datetime.now(datetime.UTC).isoformat(),
        "runs": [],
    }
    for s_idx, n in enumerate(args.scales, start=1):
        scale_run_id = make_scale_run_id(guard_info["run_id"], s_idx, len(args.scales))
        run_res = run_scale(
            n,
            args.encounters_per_participant,
            admin,
            schools,
            period,
            scale_run_id,
            args.confirm_cleanup,
        )
        results["runs"].append(run_res)

    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
