#!/usr/bin/env python3
"""Deterministic synthetic benchmark CLI for SIJARA P07 (1k / 10k / 50k participants & up to 100k screening encounters)."""
import argparse
import datetime
import json
import os
import statistics
import sys
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.test")

import django  # noqa: E402

django.setup()

from django.db import connection  # noqa: E402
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


def percentile(samples: list[float], pct: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


def measure_op(fn, iterations: int = 5) -> dict:
    latencies_ms = []
    q_counts = []
    for _ in range(iterations):
        with CaptureQueriesContext(connection) as ctx:
            t0 = time.perf_counter()
            fn()
            elapsed = (time.perf_counter() - t0) * 1000.0
        latencies_ms.append(elapsed)
        q_counts.append(len(ctx))
    return {
        "p50_ms": percentile(latencies_ms, 50),
        "p95_ms": percentile(latencies_ms, 95),
        "p99_ms": percentile(latencies_ms, 99),
        "avg_queries": round(statistics.mean(q_counts), 1),
    }


def run_scale(
    num_participants: int,
    encounters_per_participant: int,
    admin: User,
    schools: list[School],
    period: ReportingPeriod,
) -> dict:
    tracemalloc.start()
    t_seed_start = time.perf_counter()

    ScreeningRecord.objects.all().delete()
    Enrollment.objects.all().delete()
    Participant.objects.all().delete()

    base_dob = datetime.date(2011, 1, 1)
    sample_enc_nik = encrypt_nik("3174011000000001")
    participants = []
    for i in range(num_participants):
        nik = f"317401{1000000000 + i}"
        fname = f"Siswa Sintetis {i:06d}"
        participants.append(
            Participant(
                sijara_id=f"SJR-BM-{i:06d}",
                full_name=fname,
                normalized_name=normalize_name(fname),
                nik_status=Participant.NikStatus.ADA,
                nik_encrypted=sample_enc_nik,
                nik_hash=hash_nik(nik),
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

    p_rows = list(Participant.objects.order_by("sijara_id").values_list("id", flat=True))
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
                    screening_code=f"SCR-BM-{scr_count:07d}",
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

    search_metrics = measure_op(
        lambda: list(Participant.objects.filter(normalized_name__icontains="000500").only("id", "sijara_id", "full_name")[:25])
    )
    dashboard_metrics = measure_op(
        lambda: compute_screening_analytics(user=admin, year="2026"),
        iterations=5,
    )
    export_metrics = measure_op(
        lambda: list(
            ScreeningRecord.objects.select_related("participant", "school")
            .only("screening_code", "screening_date", "participant__sijara_id", "school__name")[:1000]
        ),
        iterations=5,
    )

    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    return {
        "participants": num_participants,
        "encounters": total_encounters,
        "seed_seconds": seed_sec,
        "insert_throughput_rows_per_sec": throughput,
        "peak_memory_mb": round(peak_bytes / (1024 * 1024), 2),
        "participant_search": search_metrics,
        "dashboard_analytics": dashboard_metrics,
        "export_1000_rows": export_metrics,
    }


def main():
    parser = argparse.ArgumentParser(description="SIJARA P07 Deterministic Synthetic Benchmark")
    parser.add_argument("--scales", nargs="+", type=int, default=[1000, 10000, 50000])
    parser.add_argument("--encounters-per-participant", type=int, default=2)
    args = parser.parse_args()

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
        "engine": connection.vendor,
        "timestamp_utc": datetime.datetime.now(datetime.UTC).isoformat(),
        "runs": [],
    }
    for n in args.scales:
        run_res = run_scale(n, args.encounters_per_participant, admin, schools, period)
        results["runs"].append(run_res)

    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
