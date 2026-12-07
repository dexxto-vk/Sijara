"""Tests for post-EVAPRO UX revisions: auto headerless Google Form import, quick add school, and inline case follow-up."""
from __future__ import annotations

import datetime
import io

import openpyxl
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User
from apps.cases.models import FollowUpCase
from apps.cases.services import assign_case_priority, transition_case_status
from apps.imports.models import ImportBatch, ImportRow
from apps.participants.models import Participant, ReportingPeriod, ScreeningRecord
from apps.schools.models import School, SchoolAlias


def _mk_staff(email: str, role: str) -> User:
    return User.objects.create_user(
        email=email,
        password="StrongPassword!123",
        full_name="Petugas UX",
        role=role,
        approval_status=User.ApprovalStatus.APPROVED,
        is_active=True,
        is_staff=(role == User.Role.ADMIN),
    )


def _build_headerless_google_form_xlsx(school_name: str = "MAS Manaratul Islam") -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    # Matches the exact 24-column Google Form export without a header row
    ws.append([
        "2026-11-24 09:35:07",
        "Saya menyatakan bersedia mengisi kuesioner ini secara sukarela",
        "2026-11-24",
        "Siswa Tanpa Header",
        "3174074203101999",
        "2010-03-02",
        "Jl. Madrasah No. 12, Cilandak",
        school_name,
        "Jl. Madrasah",
        None,
        "081234567890",
        "Ya", "Ya", "Tidak", "Tidak", "Tidak", "Tidak", "Tidak", "Tidak", "Tidak", "Tidak",
        "XI",
        None,
        "Tidak",
    ])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.mark.django_db
def test_import_auto_detects_headerless_google_form_and_quick_adds_school():
    admin = _mk_staff("ux_import@sijara.local", User.Role.ADMIN)
    ReportingPeriod.objects.create(
        code="UX-2026", year=2026, label="2026",
        start_date=datetime.date(2026, 1, 1), end_date=datetime.date(2026, 12, 31),
        is_active=True,
    )
    existing_sch = School.objects.create(name="SMPN 1 Cilandak", level=School.Level.SMP)

    client = Client()
    client.force_login(admin)

    xlsx_bytes = _build_headerless_google_form_xlsx("MAS Manaratul Islam")
    upload = SimpleUploadedFile(
        "gform_no_header.xlsx",
        xlsx_bytes,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    resp = client.post(
        reverse("imports:center"),
        {
            "import_file": upload,
            "dataset_type": ImportBatch.DatasetType.PARTICIPANTS,
            "instrument_code": "MMYS_10_18",
            "has_header": "auto",
            "header_row": "1",
        },
    )
    assert resp.status_code == 302
    batch = ImportBatch.objects.latest("created_at")
    assert batch.has_header is False
    assert batch.total_rows == 1
    # School not yet registered -> initially 1 INVALID row with unregistered school
    assert batch.error_rows == 1

    # Preview page lists "MAS Manaratul Islam" as unregistered school
    detail_url = reverse("imports:detail", args=[batch.id])
    detail_resp = client.get(detail_url)
    assert detail_resp.status_code == 200
    assert "MAS Manaratul Islam" in detail_resp.content.decode("utf-8")

    # Quick-add the school directly from import preview -> re-validates automatically
    add_resp = client.post(
        detail_url,
        {
            "action": "quick_add_school",
            "school_name": "MAS Manaratul Islam",
            "level": School.Level.MA,
        },
    )
    assert add_resp.status_code == 302
    batch.refresh_from_db()
    assert School.objects.filter(name="MAS Manaratul Islam").exists()
    assert batch.valid_rows == 1
    assert batch.error_rows == 0
    assert batch.rows.first().state == ImportRow.State.VALID

    # Also verify quick_add_alias works on a variant name
    xlsx_alias = _build_headerless_google_form_xlsx("SMPN Satu Cilandak")
    upload2 = SimpleUploadedFile(
        "gform_alias.xlsx",
        xlsx_alias,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    client.post(
        reverse("imports:center"),
        {
            "import_file": upload2,
            "dataset_type": ImportBatch.DatasetType.PARTICIPANTS,
            "has_header": "auto",
        },
    )
    batch2 = ImportBatch.objects.latest("created_at")
    assert batch2.error_rows == 1
    client.post(
        reverse("imports:detail", args=[batch2.id]),
        {
            "action": "quick_add_alias",
            "alias_name": "SMPN Satu Cilandak",
            "school_id": str(existing_sch.id),
        },
    )
    batch2.refresh_from_db()
    assert SchoolAlias.objects.filter(school=existing_sch, alias_name="SMPN Satu Cilandak").exists()
    assert batch2.valid_rows == 1


@pytest.mark.django_db
def test_case_detail_inline_follow_up_and_single_step_close():
    nakes = _mk_staff("ux_nakes@sijara.local", User.Role.NAKES)
    sch = School.objects.create(name="SMA UX Kasus", level=School.Level.SMA)
    per = ReportingPeriod.objects.create(
        code="UX-K-2026", year=2026, label="2026",
        start_date=datetime.date(2026, 1, 1), end_date=datetime.date(2026, 12, 31),
        is_active=True,
    )
    part = Participant.objects.create(sijara_id="SJR-UX-001", full_name="Peserta UX Kasus", normalized_name="peserta ux kasus")
    scr = ScreeningRecord.objects.create(
        screening_code="SCR-UX-001", participant=part, school=sch, period=per,
        screening_date=datetime.date(2026, 11, 24), created_by=nakes,
    )
    case = FollowUpCase.objects.create(
        participant=part, school=sch, reporting_period=per, source_screening=scr,
        status=FollowUpCase.Status.PENDING_REVIEW, created_by=nakes,
    )
    assign_case_priority(actor=nakes, case=case, priority=FollowUpCase.Priority.PRIORITY, reason="Perlu pemantauan")
    transition_case_status(
        actor=nakes, case=case, new_status=FollowUpCase.Status.FOLLOW_UP_IN_PROGRESS, reason="Mulai pendampingan"
    )

    client = Client()
    client.force_login(nakes)
    url = reverse("cases:detail", args=[case.id])

    # 1. Save follow-up note inline without closing
    resp1 = client.post(
        url,
        {
            "action": "add_follow_up",
            "activity_date": "2026-12-07",
            "activity_type": "INITIAL_REVIEW",
            "visibility": "HEALTHCARE_ONLY",
            "description": "Konseling awal tatap muka dengan siswa.",
            "outcome": "Siswa kooperatif, dijadwalkan evaluasi ulang.",
        },
    )
    assert resp1.status_code == 302
    case.refresh_from_db()
    assert case.follow_ups.count() == 1
    assert case.status == FollowUpCase.Status.FOLLOW_UP_IN_PROGRESS

    # 2. Save follow-up note AND close case in a single step
    resp2 = client.post(
        url,
        {
            "action": "add_follow_up",
            "activity_date": "2026-12-07",
            "activity_type": "COUNSELING",
            "visibility": "HEALTHCARE_ONLY",
            "description": "Evaluasi akhir kondisi membaik dan stabil.",
            "outcome": "Tindak lanjut selesai dengan pendampingan keluarga.",
            "close_after_save": "yes",
            "close_status": FollowUpCase.Status.COMPLETED,
        },
    )
    assert resp2.status_code == 302
    case.refresh_from_db()
    assert case.follow_ups.count() == 2
    assert case.status == FollowUpCase.Status.COMPLETED
