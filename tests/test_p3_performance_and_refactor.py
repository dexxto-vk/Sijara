"""Regression & performance tests for Phase 3: modular imports package, IdSequence.next_range, bulk ORM query bounds, DB-backed async worker + HTMX polling, and Guru pagination."""
import datetime

import pytest
from django.core.management import call_command
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.views import _sum_effective_targets
from apps.audit.services import AuditLog
from apps.core.models import IdSequence
from apps.imports.models import ImportBatch, ImportJob
from apps.imports.services import commit_import_batch, stage_import_batch
from apps.participants.models import (
    Participant,
    ReportingPeriod,
    ScreeningRecord,
    TargetMember,
    TargetSet,
)
from apps.participants.services import create_participant_with_enrollment, record_screening_encounter
from apps.schools.models import School, SchoolMembership
from apps.screening.models import ScreeningResult
from apps.screening.services import (
    activate_simulation_version,
    ensure_default_mmys_instrument,
    validate_algorithm_version,
)

pytestmark = pytest.mark.django_db


def _make_user(email: str, role: str) -> User:
    return User.objects.create_user(
        email=email,
        password="SijaraPass123!",
        full_name=f"User {role}",
        role=role,
        approval_status=User.ApprovalStatus.APPROVED,
        is_active=True,
        is_staff=(role == User.Role.ADMIN),
    )


def _setup_env(admin: User):
    _, algo = ensure_default_mmys_instrument(actor=admin)
    validate_algorithm_version(admin_user=admin, algo=algo)
    activate_simulation_version(admin_user=admin, algo=algo)
    school = School.objects.create(name="SMPN Phase3 Perf", level=School.Level.SMP)
    period = ReportingPeriod.objects.create(
        code="2026-P3-PERF",
        year=2026,
        label="2026 Phase 3",
        start_date=datetime.date(2026, 1, 1),
        end_date=datetime.date(2026, 12, 31),
    )
    return school, period


def test_p3_id_sequence_next_range_allocates_monotonically():
    assert IdSequence.next_range("p3_test_seq", 0) == []
    r1 = IdSequence.next_range("p3_test_seq", 5, floor_value=10)
    assert r1 == [11, 12, 13, 14, 15]
    r2 = IdSequence.next_range("p3_test_seq", 3, floor_value=0)
    assert r2 == [16, 17, 18]
    assert IdSequence.next_value("p3_test_seq") == 19


def test_p3_bulk_staging_commit_query_bounds_and_summary_audit():
    """Staging + committing 40 scored rows must execute O(1) bulk SQL queries and 1 summary AuditLog."""
    admin = _make_user("admin_p3_bulk@sijara.local", User.Role.ADMIN)
    school, period = _setup_env(admin)

    lines = ["Nama Lengkap,NIK,Tanggal Lahir,Sekolah,Kelas,Tanggal Skrining,Persetujuan,Jenis Responden,Q1,Q2,Q3,Q4,Q5,Q6,Q8"]
    for i in range(1, 41):
        nik = f"317406111112{i:04d}"
        q8 = "Ya" if i % 10 == 0 else "Tidak"
        lines.append(
            f"Peserta Bulk {i},{nik},10/05/2012,{school.name},8,15/05/2026,Bersedia,Mandiri,Tidak,Tidak,Tidak,Tidak,Tidak,Tidak,{q8}"
        )
    csv_bytes = ("\n".join(lines) + "\n").encode("utf-8")

    with CaptureQueriesContext(connection) as stage_ctx:
        batch = stage_import_batch(
            actor=admin,
            file_bytes=csv_bytes,
            file_name="bulk_40.csv",
            dataset_type=ImportBatch.DatasetType.SCREENING_RESULTS,
            period=period,
        )
    # Previously 40 rows executed ~300+ staging queries; preloaded bulk staging stays under 25 queries
    assert len(stage_ctx) < 25, f"Staging query count too high: {len(stage_ctx)}"
    assert batch.valid_rows == 40

    with CaptureQueriesContext(connection) as commit_ctx:
        created = commit_import_batch(actor=admin, batch=batch)

    # Previously 40 rows executed ~550+ commit queries; bulk commit + IdSequence.next_range stays under 35 queries
    assert len(commit_ctx) < 35, f"Commit query count too high: {len(commit_ctx)}"
    assert created == 40
    assert Participant.objects.filter(source_batch_code=batch.batch_code).count() == 40
    assert ScreeningRecord.objects.filter(import_batch_code=batch.batch_code).count() == 40
    assert ScreeningResult.objects.filter(screening__import_batch_code=batch.batch_code).count() == 40

    # Exactly 1 summary AuditLog with complete metadata (A2)
    commit_audits = list(AuditLog.objects.filter(action="import.committed", object_id=str(batch.id)))
    assert len(commit_audits) == 1
    assert commit_audits[0].metadata["created_participants"] == 40
    assert commit_audits[0].metadata["created_screenings"] == 40


def test_p3_async_import_worker_and_htmx_progress_polling():
    admin = _make_user("admin_p3_worker@sijara.local", User.Role.ADMIN)
    school, period = _setup_env(admin)

    lines = ["Nama Lengkap,NIK,Sekolah,Kelas,Tanggal Skrining,Persetujuan,Q1,Q2,Q3,Q4,Q5,Q6"]
    for i in range(1, 5):
        lines.append(
            f"Peserta Async {i},317406222222{i:04d},{school.name},9,16/05/2026,Bersedia,Tidak,Tidak,Tidak,Tidak,Tidak,Tidak"
        )
    batch = stage_import_batch(
        actor=admin,
        file_bytes=("\n".join(lines) + "\n").encode("utf-8"),
        file_name="async_4.csv",
        dataset_type=ImportBatch.DatasetType.SCREENING_RESULTS,
        period=period,
    )

    c = Client()
    c.force_login(admin)

    # With threshold=2, committing a 4-row batch MUST enqueue an ImportJob and set PROCESSING
    with override_settings(IMPORT_ASYNC_ROW_THRESHOLD=2):
        resp = c.post(reverse("imports:detail", args=[batch.id]), {"action": "commit"})
        assert resp.status_code == 302

    batch.refresh_from_db()
    assert batch.status == ImportBatch.Status.PROCESSING
    job = ImportJob.objects.get(batch=batch)
    assert job.status == ImportJob.Status.QUEUED

    # HTMX status endpoint returns polling fragment while PROCESSING
    r_poll = c.get(reverse("imports:status", args=[batch.id]), HTTP_HX_REQUEST="true")
    assert r_poll.status_code == 200
    assert 'hx-trigger="every 2s"' in r_poll.content.decode("utf-8")
    assert "HX-Refresh" not in r_poll

    # Run DB-backed management worker --once
    call_command("run_import_worker", "--once")

    batch.refresh_from_db()
    job.refresh_from_db()
    assert batch.status == ImportBatch.Status.COMMITTED
    assert job.status == ImportJob.Status.COMPLETED
    assert job.created_count == 4
    assert ScreeningRecord.objects.filter(import_batch_code=batch.batch_code).count() == 4

    # Subsequent HTMX poll instructs browser to refresh the page cleanly
    r_done = c.get(reverse("imports:status", args=[batch.id]), HTTP_HX_REQUEST="true")
    assert r_done.status_code == 200
    assert r_done["HX-Refresh"] == "true"


def test_p3_dashboard_target_sum_query_count_and_guru_pagination():
    admin = _make_user("admin_p3_dash@sijara.local", User.Role.ADMIN)
    school, period = _setup_env(admin)
    guru = _make_user("guru_p3_pag@sijara.local", User.Role.GURU)
    SchoolMembership.objects.create(user=guru, school=school, active_from=datetime.date(2026, 1, 1))

    # Create multiple TargetSets (both AGGREGATE and INDIVIDUAL) -> _sum_effective_targets MUST stay 2 queries
    for g in range(7, 10):
        TargetSet.objects.create(
            school=school,
            period=period,
            instrument_code="MMYS_10_18",
            grade=g,
            mode=TargetSet.Mode.AGGREGATE,
            target_count=100,
        )
    ts_ind = TargetSet.objects.create(
        school=school,
        period=period,
        instrument_code="MMYS_10_18",
        grade=None,
        mode=TargetSet.Mode.INDIVIDUAL,
    )
    for i in range(1, 31):
        p = create_participant_with_enrollment(
            actor=admin,
            full_name=f"Siswa Paginasi {i:02d}",
            school=school,
            grade=8,
            dob=datetime.date(2012, 5, 10),
        )
        TargetMember.objects.create(target_set=ts_ind, participant=p)
        scr_p = record_screening_encounter(
            actor=admin,
            participant=p,
            school=school,
            period=period,
            screening_date=datetime.date(2026, 5, 18),
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            respondent_type=ScreeningRecord.RespondentType.SELF,
            raw_responses={
                "q1": "Tidak", "q2": "Tidak", "q3": "Tidak",
                "q4": "Tidak", "q5": "Tidak", "q6": "Tidak",
            },
        )
        from apps.cases.services import authorize_school_support, create_case_from_screening

        c_p = create_case_from_screening(actor=admin, screening=scr_p)
        authorize_school_support(
            actor=admin,
            case=c_p,
            guru_bk_trained_by_puskesmas=True,
            puskesmas_feasibility_assessed=True,
            school_capacity_verified=True,
            assigned_school_counselor=guru,
            sanitized_guidance_notes="Pendampingan rutin.",
        )

    with CaptureQueriesContext(connection) as tgt_ctx:
        total = _sum_effective_targets(TargetSet.objects.all())
    assert total == 330
    assert len(tgt_ctx) == 2

    # Portal Guru Hasil Skrining paginates at 25 per page
    cg = Client()
    cg.force_login(guru)
    r_p1 = cg.get(reverse("accounts:guru_hasil"))
    assert r_p1.status_code == 200
    assert len(r_p1.context["safe_rows"]) == 25
    assert r_p1.context["page_obj"].paginator.num_pages == 2

    r_p2 = cg.get(reverse("accounts:guru_hasil") + "?page=2")
    assert r_p2.status_code == 200
    assert len(r_p2.context["safe_rows"]) == 5
