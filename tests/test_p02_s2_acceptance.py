"""P02 Stage S2 Acceptance Test Suite: multi-sheet import, fuzzy mapping, repeat screening, transfer, search, and security."""
import datetime
import io
import openpyxl
import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from apps.accounts.models import User
from apps.imports.models import ImportBatch, ImportMappingTemplate, ImportRow
from apps.imports.services import (
    cancel_import_batch,
    commit_import_batch,
    inspect_workbook_sheets,
    rollback_import_batch,
    stage_import_batch,
    suggest_column_mapping,
    update_batch_mapping,
)
from apps.participants.models import Enrollment, Participant, ParticipantChangeLog, ReportingPeriod, ScreeningRecord
from apps.participants.normalizers import parse_flexible_date
from apps.participants.services import (
    create_participant_with_enrollment,
    record_screening_encounter,
    search_screenings,
    transfer_participant_school,
    update_participant_profile,
)
from apps.schools.models import School


def test_parse_flexible_date_ddmmyyyy():
    d, err = parse_flexible_date("30/11/2026")
    assert err is None
    assert d == datetime.date(2026, 11, 30)

    d2, err2 = parse_flexible_date("31/02/2026")
    assert d2 is None
    assert err2 is not None


@pytest.mark.django_db
def test_p02_school_transfer_and_profile_changelog_preserve_history():
    nakes = User.objects.create_user(
        email="nakes@sijara.local", full_name="Nakes", password="Pass2026!",
        role=User.Role.NAKES, approval_status=User.ApprovalStatus.APPROVED,
    )
    smp = School.objects.create(name="SMP A (Fiktif)", level=School.Level.SMP)
    sma = School.objects.create(name="SMA A (Fiktif)", level=School.Level.SMA)

    p = create_participant_with_enrollment(
        actor=nakes, full_name="Rina (Fiktif)", school=smp, grade=9, address_text="Cipete"
    )
    update_participant_profile(
        actor=nakes, participant=p, full_name="Rina (Fiktif)", nik_plain="3174060505110001", address_text="Jl. Cipete 10"
    )
    assert ParticipantChangeLog.objects.filter(participant=p, field_name="nik_status").exists()

    transfer_participant_school(actor=nakes, participant=p, new_school=sma, grade=10)
    assert p.enrollments.count() == 2
    assert p.enrollments.filter(status=Enrollment.Status.TRANSFERRED).count() == 1
    assert p.current_enrollment.school == sma
    assert p.current_enrollment.grade == 10


@pytest.mark.django_db
def test_p02_multisheet_screening_import_repeat_screening_and_rollback():
    nakes = User.objects.create_user(
        email="nakes2@sijara.local", full_name="Nakes 2", password="Pass2026!",
        role=User.Role.NAKES, approval_status=User.ApprovalStatus.APPROVED,
    )
    smp = School.objects.create(name="SMP A (Fiktif)", level=School.Level.SMP)
    period = ReportingPeriod.objects.create(
        code="2026-11", period_type=ReportingPeriod.PeriodType.MONTH, year=2026, month=11,
        label="November 2026", start_date=datetime.date(2026, 11, 1), end_date=datetime.date(2026, 11, 30),
    )

    # Multi-sheet workbook: Dashboard (non-raw) + Skrining MMYS (header on row 2)
    wb = openpyxl.Workbook()
    ws0 = wb.active
    ws0.title = "Dashboard"
    ws0.append(["Total", "=1+1"])
    ws1 = wb.create_sheet("Skrining MMYS")
    ws1.append(["Judul"])
    ws1.append(["Nama Siswa", "NIK", "Asal Sekolah", "Kelas", "Tanggal Lahir", "Tanggal Pemeriksaan", "Q1", "Q2", "Q3"])
    ws1.append(["Andi (Fiktif)", "3174060102120007", "SMP A (Fiktif)", "VIII-A", "01/02/2012", "15/11/2026", "Tidak", "Tidak", "Tidak"])
    buf = io.BytesIO()
    wb.save(buf)
    xlsx_bytes = buf.getvalue()

    sheets = inspect_workbook_sheets(xlsx_bytes, "multi.xlsx")
    assert sheets[0]["is_likely_raw"] is False
    assert sheets[1]["is_likely_raw"] is True

    suggested, conf = suggest_column_mapping(["Nama Siswa", "Tanggal Pemeriksaan", "Kolom Acak"])
    assert suggested["full_name"] == "Nama Siswa"
    assert conf["full_name"] == 100

    # Stage screening import on sheet 2 with header_row=2
    batch = stage_import_batch(
        actor=nakes,
        file_bytes=xlsx_bytes,
        file_name="multi.xlsx",
        dataset_type=ImportBatch.DatasetType.SCREENING_RESULTS,
        period=period,
        sheet_name="Skrining MMYS",
        has_header=True,
        header_row=2,
    )
    assert batch.valid_rows == 1
    update_batch_mapping(actor=nakes, batch=batch, column_map=batch.column_map, template_name="Tpl MMYS")
    assert ImportMappingTemplate.objects.filter(name="Tpl MMYS").exists()

    commit_import_batch(actor=nakes, batch=batch)
    andi = Participant.objects.get(full_name="Andi (Fiktif)")
    assert ScreeningRecord.objects.filter(participant=andi).count() == 1

    # Legitimate repeat screening for same exact participant creates a second historical record
    batch2 = stage_import_batch(
        actor=nakes,
        file_bytes=xlsx_bytes,
        file_name="multi_ulang.xlsx",
        dataset_type=ImportBatch.DatasetType.SCREENING_RESULTS,
        period=period,
        sheet_name="Skrining MMYS",
        has_header=True,
        header_row=2,
    )
    commit_import_batch(actor=nakes, batch=batch2, override_duplicate=True, override_reason="Skrining ulang sah")
    assert ScreeningRecord.objects.filter(participant=andi).count() == 2

    # Rollback batch2 removes only second screening while preserving participant and first screening
    reverted = rollback_import_batch(actor=nakes, batch=batch2, reason="Uji duplikat batch kedua")
    assert reverted == 1
    assert ScreeningRecord.objects.filter(participant=andi).count() == 1
    batch2.refresh_from_db()
    assert batch2.rollback_reason == "Uji duplikat batch kedua"
    assert batch2.rolled_back_by == nakes


@pytest.mark.django_db
def test_p02_malformed_file_and_cancel_staging():
    nakes = User.objects.create_user(
        email="nakes3@sijara.local", full_name="Nakes 3", password="Pass2026!",
        role=User.Role.NAKES, approval_status=User.ApprovalStatus.APPROVED,
    )
    with pytest.raises(ValidationError):
        stage_import_batch(actor=nakes, file_bytes=b"bukan-zip-excel", file_name="palsu.xlsx")
    with pytest.raises(ValidationError):
        stage_import_batch(actor=nakes, file_bytes=b"abc", file_name="skrip.exe")

    b = ImportBatch.objects.create(file_name="draft.csv", file_hash="abc", uploaded_by=nakes)
    cancel_import_batch(actor=nakes, batch=b)
    b.refresh_from_db()
    assert b.status == ImportBatch.Status.CANCELLED


@pytest.mark.django_db
def test_p02_search_screenings_respects_school_isolation(client):
    nakes = User.objects.create_user(
        email="nakes4@sijara.local", full_name="Nakes 4", password="Pass2026!",
        role=User.Role.NAKES, approval_status=User.ApprovalStatus.APPROVED,
    )
    guru = User.objects.create_user(
        email="guru4@sijara.local", full_name="Guru 4", password="Pass2026!",
        role=User.Role.GURU, approval_status=User.ApprovalStatus.APPROVED,
    )
    smp = School.objects.create(name="SMP A (Fiktif)", level=School.Level.SMP)
    sma = School.objects.create(name="SMA A (Fiktif)", level=School.Level.SMA)
    from apps.schools.models import SchoolMembership
    SchoolMembership.objects.create(user=guru, school=smp)

    period = ReportingPeriod.objects.create(
        code="2026-Y", period_type=ReportingPeriod.PeriodType.YEAR, year=2026,
        label="Tahun 2026", start_date=datetime.date(2026, 1, 1), end_date=datetime.date(2026, 12, 31),
    )
    p_smp = create_participant_with_enrollment(actor=nakes, full_name="Siswa SMP", school=smp, grade=8)
    p_sma = create_participant_with_enrollment(actor=nakes, full_name="Siswa SMA", school=sma, grade=11)
    record_screening_encounter(
        actor=nakes, participant=p_smp, school=smp, period=period, screening_date=datetime.date(2026, 11, 20)
    )
    record_screening_encounter(
        actor=nakes, participant=p_sma, school=sma, period=period, screening_date=datetime.date(2026, 11, 20)
    )

    assert search_screenings(user=nakes).count() == 2
    assert search_screenings(user=guru).count() == 1
    assert search_screenings(user=guru).first().school == smp

    client.force_login(guru)
    assert client.get(reverse("participants:screenings")).status_code == 403
