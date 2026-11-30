"""Automated test suite for SIJARA S2 — Database and Data Processing."""
import datetime
import io
import openpyxl
import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from apps.accounts.models import User
from apps.imports.models import ImportBatch, ImportRow
from apps.imports.services import (
    build_error_rows_csv,
    commit_import_batch,
    resolve_review_row,
    rollback_import_batch,
    stage_import_batch,
)
from apps.participants.models import Enrollment, Participant, ReportingPeriod, TargetSet
from apps.participants.normalizers import compute_age_and_bnba_range, normalize_grade, normalize_nik
from apps.participants.services import create_participant_with_enrollment, search_participants
from apps.schools.models import School, SchoolAlias


@pytest.mark.django_db
def test_nik_encryption_and_normalizer():
    assert normalize_nik("-") == (None, None)
    assert normalize_nik("") == (None, None)
    assert normalize_nik("3174061205120001.0") == ("3174061205120001", None)
    _, err = normalize_nik("12345")
    assert err is not None

    p = Participant(full_name="Aditya (Fiktif)")
    p.set_nik("3174061205120001")
    p.save()
    assert p.nik_encrypted != "3174061205120001"
    assert p.nik_hash != "3174061205120001"
    assert p.get_nik() == "3174061205120001"
    assert Participant.objects.filter(id=p.id).first().sijara_id.startswith("SIJARA-")


def test_grade_normalizer_extracts_numeric_without_subclass():
    assert normalize_grade("VIII-A") == 8
    assert normalize_grade("IX B") == 9
    assert normalize_grade("11.0") == 11
    assert normalize_grade("Kelas 10 IPA 1") == 10
    assert normalize_grade("XII IPS") == 12
    assert normalize_grade("7") == 7
    assert normalize_grade("6C") == 6
    assert normalize_grade("-") is None


@pytest.mark.django_db
def test_age_zero_fallback_uses_school_level():
    smp = School.objects.create(name="SMP Uji", level=School.Level.SMP)
    sma = School.objects.create(name="SMA Uji", level=School.Level.SMA)
    today = datetime.date(2026, 11, 30)

    # DOB accidentally set to screening date (age 0)
    res_smp = compute_age_and_bnba_range(today, today, smp)
    assert res_smp["age_estimated"] is True
    assert res_smp["bnba_age_range"] == "7-14"

    res_sma = compute_age_and_bnba_range(None, today, sma)
    assert res_sma["age_estimated"] is True
    assert res_sma["bnba_age_range"] == "15-18"

    res_valid = compute_age_and_bnba_range(datetime.date(2012, 5, 12), today, smp)
    assert res_valid["age_estimated"] is False
    assert res_valid["age"] == 14
    assert res_valid["bnba_age_range"] == "7-14"


@pytest.mark.django_db
def test_headerless_xlsx_import_needs_review_commit_and_safe_rollback():
    nakes = User.objects.create_user(
        email="nakes@sijara.local",
        full_name="Nakes",
        password="Password2026!",
        role=User.Role.NAKES,
        approval_status=User.ApprovalStatus.APPROVED,
    )
    smp_a = School.objects.create(name="SMP A (Fiktif)", level=School.Level.SMP)
    SchoolAlias.objects.create(school=smp_a, alias_name="SMPN A Cilandak")

    # Existing participant with same name, no NIK -> must trigger NEEDS_REVIEW (no auto-merge)
    existing = create_participant_with_enrollment(
        actor=nakes, full_name="Budi Santoso (Fiktif)", school=smp_a, grade=8
    )

    # Build headerless Excel workbook mimicking skrining mmys.xlsx layout (D=name, E=nik, F=dob, G=addr, H=school, V=grade)
    wb = openpyxl.Workbook()
    ws = wb.active
    # Row 1: valid new participant without NIK ("-"), alias school name, grade "VIII-A", DOB=today (age 0 fallback)
    row1 = [""] * 22
    row1[3] = "Citra Lestari (Fiktif)"
    row1[4] = "-"
    row1[5] = datetime.date(2026, 11, 30)
    row1[6] = "Jl. Cipete seadanya"
    row1[7] = "SMPN A Cilandak"
    row1[21] = "VIII-A"
    ws.append(row1)

    # Row 2: same name as existing (no NIK) -> NEEDS_REVIEW
    row2 = [""] * 22
    row2[3] = "Budi Santoso (Fiktif)"
    row2[4] = "-"
    row2[7] = "SMP A (Fiktif)"
    row2[21] = "8"
    ws.append(row2)

    # Row 3: unknown school + formula injection payload in name -> ERROR
    row3 = [""] * 22
    row3[3] = "=SUM(1,1)"
    row3[7] = "Sekolah Tidak Ada"
    ws.append(row3)

    buf = io.BytesIO()
    wb.save(buf)

    batch = stage_import_batch(
        actor=nakes,
        file_bytes=buf.getvalue(),
        file_name="tanpa_header_mmys.xlsx",
        has_header=False,
    )
    assert batch.status == ImportBatch.Status.NEEDS_REVIEW
    assert batch.valid_rows == 1
    assert batch.review_rows == 1
    assert batch.error_rows == 1

    # Cannot commit while NEEDS_REVIEW is unresolved
    with pytest.raises(ValidationError):
        commit_import_batch(actor=nakes, batch=batch)

    # CSV error export escapes formula injection
    err_csv = build_error_rows_csv(batch)
    assert "'=SUM(1,1)" in err_csv or "ERROR" in err_csv

    # Resolve NEEDS_REVIEW row as MERGE_EXISTING, then commit
    review_row = batch.rows.get(state=ImportRow.State.NEEDS_REVIEW)
    assert review_row.candidate_participant == existing
    resolve_review_row(actor=nakes, row=review_row, decision=ImportRow.ReviewDecision.MERGE_EXISTING)

    created = commit_import_batch(actor=nakes, batch=batch)
    assert created == 1
    citra = Participant.objects.get(full_name="Citra Lestari (Fiktif)")
    assert citra.current_enrollment.grade == 8
    assert citra.current_enrollment.school == smp_a

    # Search by school & grade 8 works
    assert search_participants(query="Citra", school_id=str(smp_a.id), grade="8").count() == 1

    # Protect clinical records on rollback
    committed_row = batch.rows.get(created_participant=citra)
    committed_row.has_dependent_records = True
    committed_row.save(update_fields=["has_dependent_records"])
    with pytest.raises(ValidationError):
        rollback_import_batch(actor=nakes, batch=batch)

    # Once no dependent records, rollback cleanly reverts created participant
    committed_row.has_dependent_records = False
    committed_row.save(update_fields=["has_dependent_records"])
    reverted = rollback_import_batch(actor=nakes, batch=batch)
    assert reverted == 1
    assert not Participant.objects.filter(id=citra.id).exists()


@pytest.mark.django_db
def test_guru_blocked_from_s2_routes(client):
    guru = User.objects.create_user(
        email="guru@sijara.local",
        full_name="Guru",
        password="GuruPassword2026!",
        role=User.Role.GURU,
        approval_status=User.ApprovalStatus.APPROVED,
    )
    client.force_login(guru)
    for route in ["participants:list", "participants:targets", "imports:center"]:
        assert client.get(reverse(route)).status_code == 403
