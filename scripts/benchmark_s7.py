#!/usr/bin/env python3
"""Safe, isolated deterministic synthetic benchmark CLI for SIJARA P07.1 (v0.8.1).

Safety guarantees:
- Rejects PRODUCTION, STAGING, or unrecognized/non-isolated databases (fail-closed).
- Requires explicit --authorize-benchmark flag.
- Tags all synthetic records with a unique --run-id prefix.
- Supports --dry-run (validates isolation & prints plan without mutating DB).
- Cleanup (--confirm-cleanup) deletes ONLY records matching the current run-id tag
  (NEVER runs unscoped .all().delete()).
- Reports Python tracemalloc peak AND process RSS peak (psutil) separately.
- Distinguishes ORM/function latency, DB query time, and full HTTP request latency (Django test client).
"""
import argparse
import datetime
import json
import os
import statistics
import sys
import time
import tracemalloc
import uuid
from pathlib import Path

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


def assert_isolated_benchmark_environment(*, authorized: bool) -> dict:
    """Fail-closed safety gate preventing accidental execution against production, staging, or non-isolated DBs."""
    if not authorized:
        raise RuntimeError(
            "Benchmark diblokir: wajib menyertakan flag eksplisit --authorize-benchmark "
            "untuk mengonfirmasi eksekusi pada database terisolasi."
        )

    env = (getattr(settings, "SIJARA_ENVIRONMENT", "") or "").strip().upper()
    if env in BLOCKED_ENVIRONMENTS or env not in ALLOWED_BENCHMARK_ENVIRONMENTS:
        raise RuntimeError(
            f"Benchmark diblokir (fail-closed): SIJARA_ENVIRONMENT='{env}' tidak diizinkan untuk benchmark sintetis."
        )

    db_cfg = settings.DATABASES.get("default", {})
    db_name = str(db_cfg.get("NAME", ""))
    db_name_lower = db_name.lower()
    allowed_tokens = ("test", "bench", "sim", "tmp", ":memory:")
    if not any(tok in db_name_lower for tok in allowed_tokens):
        raise RuntimeError(
            f"Benchmark diblokir (fail-closed): nama database '{db_name}' tidak mengandung penanda isolasi "
            "(test/bench/sim/tmp/:memory:). Gunakan database khusus benchmark terisolasi."
        )

    return {"environment": env, "engine": connection.vendor, "database_name": db_name}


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


def cleanup_run_records(run_id: str) -> dict:
    """Delete ONLY synthetic records tagged with this specific run_id (never unscoped .all().delete())."""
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

    # Clean only any prior records for THIS exact run_id
    cleanup_run_records(run_id)

    base_dob = datetime.date(2011, 1, 1)
    sample_enc_nik = encrypt_nik("3174011000000001")
    prefix_p = f"SJR-{run_id}-"
    prefix_s = f"SCR-{run_id}-"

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
    export_metrics = measure_op(
        lambda: list(
            ScreeningRecord.objects.filter(screening_code__startswith=prefix_s)
            .select_related("participant", "school")
            .only("screening_code", "screening_date", "participant__sijara_id", "school__name")[:1000]
        ),
        iterations=5,
    )

    # 2. Full HTTP request-cycle latency (middleware + auth + view + template rendering)
    http_client = Client()
    http_client.force_login(admin)
    http_healthz_metrics = measure_op(lambda: http_client.get("/healthz/", HTTP_HOST="127.0.0.1"), iterations=5)
    http_dashboard_metrics = measure_op(lambda: http_client.get("/analitik/dashboard/", HTTP_HOST="127.0.0.1"), iterations=5)

    _, peak_tracemalloc_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    rss_peak_mb = round(proc.memory_info().rss / (1024 * 1024), 2)

    cleanup_summary = cleanup_run_records(run_id) if confirm_cleanup else {"skipped": True}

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
            "export_1000_rows": export_metrics,
        },
        "http_request_latency": {
            "healthz_get": http_healthz_metrics,
            "analytics_dashboard_get": http_dashboard_metrics,
        },
        "cleanup": cleanup_summary,
    }


def main():
    parser = argparse.ArgumentParser(description="SIJARA P07.1 Safe Isolated Synthetic Benchmark")
    parser.add_argument("--scales", nargs="+", type=int, default=[1000, 10000, 50000])
    parser.add_argument("--encounters-per-participant", type=int, default=2)
    parser.add_argument("--run-id", type=str, default=f"B{uuid.uuid4().hex[:4].upper()}")
    parser.add_argument("--authorize-benchmark", action="store_true", help="Wajib diisi untuk eksekusi pada DB terisolasi.")
    parser.add_argument("--dry-run", action="store_true", help="Validasi isolasi dan tampilkan rencana tanpa mengubah database.")
    parser.add_argument("--confirm-cleanup", action="store_true", help="Hapus HANYA catatan sintetis ber-tag run-id setelah selesai.")
    args = parser.parse_args()

    guard_info = assert_isolated_benchmark_environment(authorized=args.authorize_benchmark)

    if args.dry_run:
        print(
            json.dumps(
                {
                    "dry_run": True,
                    "guard": guard_info,
                    "run_id": args.run_id,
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
        scale_run_id = f"{args.run_id[:5]}{s_idx}"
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
