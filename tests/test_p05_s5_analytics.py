"""Comprehensive automated test suite for SIJARA P05 — Stage S5: Analytics, Dashboard & Reporting Engine (v0.6.0)."""
import datetime
import html
import io
import time

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from openpyxl import load_workbook
from pypdf import PdfReader

from apps.accounts.models import User
from apps.analytics.aggregations import (
    NO_DENOMINATOR_MSG,
    RECONCILIATION_MSG,
    SUPPRESSED_LABEL,
    apply_teacher_cell_suppression,
    compare_reporting_periods,
    compute_case_analytics,
    compute_data_quality_metrics,
    compute_risk_analytics,
    compute_screening_analytics,
    compute_screening_coverage,
)
from apps.analytics.export_services import generate_report_run, read_report_run_file
from apps.analytics.models import DatasetType, DenominatorSource, ReportRun
from apps.analytics.report_builder import (
    delete_report_template,
    duplicate_report_template,
    get_available_fields,
    save_report_template,
)
from apps.analytics.selectors import SIMULATION_REPORT_LABEL, get_teacher_school_analytics
from apps.cases.services import create_case_from_screening, create_referral
from apps.participants.models import ReportingPeriod, ScreeningRecord, TargetMember, TargetSet
from apps.participants.services import create_participant_with_enrollment, record_screening_encounter
from apps.schools.models import School, SchoolMembership
from apps.screening.mmys_reference import MMYS_10_18_SCORING_RULES
from apps.screening.models import AlgorithmVersion, Instrument
from apps.screening.services import (
    activate_simulation_version,
    create_algorithm_draft,
    ensure_default_mmys_instrument,
    score_screening_record,
    validate_algorithm_version,
)


def _make_user(email: str, role: str, *, school: School | None = None) -> User:
    u = User.objects.create_user(
        email=email,
        full_name=f"User {role} {email.split('@')[0]}",
        password="StrongPassword123!",
        role=role,
        approval_status=User.ApprovalStatus.APPROVED,
        is_active=True,
        assigned_school=school,
    )
    if school is not None:
        SchoolMembership.objects.get_or_create(user=u, school=school)
    return u


def _make_period(code: str = "NOV-2026", label: str = "November 2026", month: int = 11) -> ReportingPeriod:
    return ReportingPeriod.objects.create(
        code=code,
        label=label,
        year=2026,
        month=month,
        start_date=datetime.date(2026, month, 1),
        end_date=datetime.date(2026, month, 28),
    )


def _activate_sim_mmys(admin: User, version: str = "v1.0-s5"):
    inst, _ = ensure_default_mmys_instrument()
    algo = create_algorithm_draft(
        admin_user=admin,
        instrument=inst,
        version_number=version,
        scoring_rules=MMYS_10_18_SCORING_RULES,
        reference_document="Buku Saku 2026",
        change_description=f"Simulasi {version}",
    )
    validate_algorithm_version(admin_user=admin, algo=algo)
    return activate_simulation_version(admin_user=admin, algo=algo)


def test_p05_small_group_and_complementary_suppression():
    """Enforce n<5 suppression, 0 visible as 0, and complementary suppression preventing subtraction reconstruction."""
    # Case 1: 0 stays 0, >=5 stays exact when no cell is 1..4
    res_safe = apply_teacher_cell_suppression({"NORMAL": 10, "RINGAN": 6, "BERAT": 0})
    assert res_safe["NORMAL"]["display"] == "10"
    assert res_safe["RINGAN"]["display"] == "6"
    assert res_safe["BERAT"]["display"] == "0"
    assert res_safe["BERAT"]["suppressed"] is False

    # Case 2: Exactly ONE cell in 1..4 -> complementary suppression MUST also hide smallest other non-zero cell
    res_comp = apply_teacher_cell_suppression({"NORMAL": 12, "RINGAN": 2, "BERAT": 0})
    assert res_comp["RINGAN"]["suppressed"] is True
    assert res_comp["RINGAN"]["display"] == SUPPRESSED_LABEL
    assert res_comp["RINGAN"]["chart_value"] is None
    assert res_comp["NORMAL"]["suppressed"] is True
    assert res_comp["NORMAL"]["complementary"] is True
    assert res_comp["NORMAL"]["chart_value"] is None
    assert res_comp["BERAT"]["display"] == "0"

    # Case 3: Two cells in 1..4 -> both primary suppressed, >=5 remains visible
    res_two = apply_teacher_cell_suppression({"NORMAL": 15, "RINGAN": 3, "BERAT": 1})
    assert res_two["RINGAN"]["suppressed"] is True
    assert res_two["BERAT"]["suppressed"] is True
    assert res_two["NORMAL"]["suppressed"] is False
    assert res_two["NORMAL"]["display"] == "15"


@pytest.mark.django_db
def test_p05_coverage_three_denominator_modes_over_100_and_missing():
    """Verify 3 denominator modes never sum individual+aggregate, preserve >100% with warning, and report missing denominator."""
    admin = _make_user("admin.cov@sijara.local", User.Role.ADMIN)
    s1 = School.objects.create(name="SMPN 86 Jakarta", level=School.Level.SMP, kelurahan="Cilandak Barat")
    s2 = School.objects.create(name="SMPN 68 Jakarta", level=School.Level.SMP, kelurahan="Cipete Selatan")
    School.objects.create(name="SMAN 34 Jakarta", level=School.Level.SMA, kelurahan="Pondok Labu")
    p1 = _make_period("OKT-2026", "Oktober 2026", 10)
    p2 = _make_period("NOV-2026", "November 2026", 11)
    _activate_sim_mmys(admin)

    # S1 has BOTH individual (2 eligible) and aggregate (10) in different grade slots; AUTO picks individual (2), NEVER 12
    ts_s1_ind = TargetSet.objects.create(school=s1, period=p1, mode=TargetSet.Mode.INDIVIDUAL, grade=8)
    TargetSet.objects.create(school=s1, period=p1, mode=TargetSet.Mode.AGGREGATE, grade=9, target_count=10)
    # S2 has aggregate only (2), and 3 unique students screened -> 150.0% with reconciliation flag!
    TargetSet.objects.create(school=s2, period=p1, mode=TargetSet.Mode.AGGREGATE, target_count=2)
    # S3 has NO target at all -> "Data sasaran belum tersedia."

    for idx in range(1, 3):
        pt = create_participant_with_enrollment(actor=admin, full_name=f"Siswa S1-{idx}", school=s1, grade=8)
        TargetMember.objects.create(target_set=ts_s1_ind, participant=pt, grade=8)
        record_screening_encounter(
            actor=admin, participant=pt, school=s1, period=p1, screening_date=datetime.date(2026, 10, 10),
            raw_responses={"Q1": "Tidak", "Q2": "Tidak", "Q3": "Tidak", "Q4": "Tidak", "Q5": "Tidak", "Q6": "Tidak"},
        )
        # Repeat encounter for same participant -> must NOT double-count unique_screened!
        if idx == 1:
            record_screening_encounter(
                actor=admin, participant=pt, school=s1, period=p1, screening_date=datetime.date(2026, 10, 20),
                raw_responses={"Q1": "Tidak", "Q2": "Tidak", "Q3": "Tidak", "Q4": "Tidak", "Q5": "Tidak", "Q6": "Tidak"},
            )

    for idx in range(1, 4):
        pt = create_participant_with_enrollment(actor=admin, full_name=f"Siswa S2-{idx}", school=s2, grade=8)
        record_screening_encounter(
            actor=admin, participant=pt, school=s2, period=p1, screening_date=datetime.date(2026, 10, 12),
            raw_responses={"Q1": "Ya", "Q2": "Ya", "Q3": "Ya", "Q4": "Tidak", "Q5": "Tidak", "Q6": "Tidak"},
        )

    # AUTO_INDIVIDUAL_FIRST: S1=2 (individual, NOT 2+10), S2=2 (aggregate fallback), S3=0
    cov_auto = compute_screening_coverage(user=admin, period_id=str(p1.id), denominator_source=DenominatorSource.AUTO_INDIVIDUAL_FIRST)
    assert cov_auto["total_targets"] == 4
    assert cov_auto["total_unique_screened"] == 5
    assert cov_auto["total_encounters"] == 6
    assert cov_auto["overall_coverage_pct"] == 125.0  # Never capped at 100%
    assert cov_auto["reconciliation_flag"] is True
    assert cov_auto["status_note"] == RECONCILIATION_MSG

    s2_row = next(r for r in cov_auto["by_school"] if r["school_name"] == "SMPN 68 Jakarta")
    assert s2_row["coverage_pct"] == 150.0
    assert s2_row["reconciliation_flag"] is True

    s3_row = next(r for r in cov_auto["by_school"] if r["school_name"] == "SMAN 34 Jakarta")
    assert s3_row["coverage_pct"] is None
    assert s3_row["status_note"] == NO_DENOMINATOR_MSG

    # INDIVIDUAL_ONLY: only S1 (2)
    cov_ind = compute_screening_coverage(user=admin, period_id=str(p1.id), denominator_source=DenominatorSource.INDIVIDUAL_ONLY)
    assert cov_ind["total_targets"] == 2

    # AGGREGATE_ONLY: S1(10) + S2(2) = 12
    cov_agg = compute_screening_coverage(user=admin, period_id=str(p1.id), denominator_source=DenominatorSource.AGGREGATE_ONLY)
    assert cov_agg["total_targets"] == 12

    # Period comparison
    comp = compare_reporting_periods(user=admin, period_a=p1, period_b=p2)
    assert comp["period_a"]["coverage"]["total_unique_screened"] == 5
    assert comp["period_b"]["coverage"]["total_unique_screened"] == 0


@pytest.mark.django_db
def test_p05_instrument_agnostic_comparability_risk_cases_and_data_quality():
    """Verify incompatible algorithm warning, dynamic non-MMYS instrument fields, Q7-Q11 participants vs encounters, and optional NIK DQ."""
    admin = _make_user("admin.an@sijara.local", User.Role.ADMIN)
    school = School.objects.create(name="SMPN 86 Jakarta", level=School.Level.SMP, kelurahan="Cilandak Barat")
    guru = _make_user("guru.an@sijara.local", User.Role.GURU, school=school)
    period = _make_period()

    algo1 = _activate_sim_mmys(admin, "v1.0-cmp")
    # Second incompatible algorithm version with modified rule map
    inst_mmys, _ = ensure_default_mmys_instrument()
    custom_rules = dict(MMYS_10_18_SCORING_RULES)
    custom_rules["custom_note"] = "incompatible_rules"
    algo2 = AlgorithmVersion.objects.create(
        instrument=inst_mmys,
        version_number="v2.0-incompat",
        status=AlgorithmVersion.Status.ACTIVE_SIMULATION,
        validation_passed=True,
        scoring_rules=custom_rules,
        created_by=admin,
    )

    p1 = create_participant_with_enrollment(
        actor=admin, full_name="Peserta Risiko 1", school=school, grade=8, dob=datetime.date(2012, 5, 10)
    )
    s_rec1 = record_screening_encounter(
        actor=admin, participant=p1, school=school, period=period, screening_date=datetime.date(2026, 11, 5),
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=ScreeningRecord.RespondentType.SELF,
        raw_responses={"Q1": "Ya", "Q2": "Ya", "Q3": "Ya", "Q4": "Tidak", "Q5": "Tidak", "Q6": "Tidak", "Q8": "Ya", "Q9": ""},
    )
    score_screening_record(screening=s_rec1, algorithm=algo1, actor=admin, allow_recalculate=True)
    # Second encounter for SAME participant with Q8=Ya, scored under algo2 -> 1 unique participant, 2 encounters!
    s_rec2 = record_screening_encounter(
        actor=admin, participant=p1, school=school, period=period, screening_date=datetime.date(2026, 11, 12),
        consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        respondent_type=ScreeningRecord.RespondentType.SELF,
        raw_responses={"Q1": "Tidak", "Q2": "Tidak", "Q3": "Tidak", "Q4": "Tidak", "Q5": "Tidak", "Q6": "Tidak", "Q8": "Ya", "Q10": "Mungkin"},
    )
    score_screening_record(screening=s_rec2, algorithm=algo2, actor=admin, allow_recalculate=True)

    scr_an = compute_screening_analytics(user=admin)
    assert scr_an["comparability_warning"] is True
    assert len(scr_an["by_version"]) == 2

    risk_an = compute_risk_analytics(user=admin)
    q8 = next(i for i in risk_an["items"] if i["code"] == "Q8")
    assert q8["positive_participants"] == 1
    assert q8["positive_encounters"] == 2
    q10 = next(i for i in risk_an["items"] if i["code"] == "Q10")
    assert q10["invalid_encounters"] == 1

    # Teacher blocked from Q7-Q11 risk analytics
    with pytest.raises(PermissionDenied):
        compute_risk_analytics(user=guru)

    # Dynamic non-MMYS instrument (PHQ-4) compatibility in Report Builder
    phq4, _ = Instrument.objects.get_or_create(code="PHQ_4", defaults={"name": "PHQ-4 Dewasa/Remaja", "min_age": 15, "max_age": 99})
    AlgorithmVersion.objects.create(
        instrument=phq4,
        version_number="v1.0",
        status=AlgorithmVersion.Status.DRAFT,
        question_definitions=[{"code": "phq1", "label": "PHQ1: Merasa gugup"}, {"code": "phq2", "label": "PHQ2: Sulit menghentikan khawatir"}],
        scoring_rules={},
        created_by=admin,
    )
    phq_fields = get_available_fields(user=admin, dataset_type=DatasetType.SCREENING_RECORDS, instrument_code="PHQ_4")
    assert "resp_phq1" in phq_fields
    assert "resp_phq2" in phq_fields

    # Case & Data Quality analytics
    case = create_case_from_screening(actor=admin, screening=s_rec1)
    create_referral(actor=admin, case=case, destination_facility="RSUD Pasar Minggu", referral_reason="Evaluasi")
    ca = compute_case_analytics(user=admin)
    assert ca["cases"]["total"] == 1
    assert ca["referrals"]["total"] == 1

    dq = compute_data_quality_metrics(user=admin)
    assert dq["missing_nik_optional"] == 1
    assert "opsional" in dq["missing_nik_note"].lower()


@pytest.mark.django_db
def test_p05_report_runs_csv_xlsx_pdf_immutability_rbac_and_teacher_dashboard(client, tmp_path, settings):
    """Verify CSV/XLSX/PDF exports, simulation watermark, immutable ReportRun, private download RBAC, and suppressed Teacher Dashboard."""
    settings.PRIVATE_STORAGE_ROOT = tmp_path / "private_storage"

    admin = _make_user("admin.rpt@sijara.local", User.Role.ADMIN)
    pj = _make_user("pj.rpt@sijara.local", User.Role.PJ_KESWA)
    nakes = _make_user("nakes.rpt@sijara.local", User.Role.NAKES)
    school = School.objects.create(name="SMPN 86 Jakarta", level=School.Level.SMP, kelurahan="Cilandak Barat")
    guru = _make_user("guru.rpt@sijara.local", User.Role.GURU, school=school)
    period = _make_period()
    _activate_sim_mmys(admin)

    # Create 7 normal + 2 ringan -> triggers n<5 + complementary suppression on Teacher Dashboard!
    for i in range(1, 8):
        pt = create_participant_with_enrollment(
            actor=admin, full_name=f"=HYPERLINK Siswa {i}" if i == 1 else f"Siswa Normal {i}",
            school=school, grade=8, dob=datetime.date(2012, 5, 10), nik_plain=f"31740601011200{i:02d}",
        )
        record_screening_encounter(
            actor=admin, participant=pt, school=school, period=period, screening_date=datetime.date(2026, 11, 10),
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            respondent_type=ScreeningRecord.RespondentType.SELF,
            raw_responses={"Q1": "Tidak", "Q2": "Tidak", "Q3": "Tidak", "Q4": "Tidak", "Q5": "Tidak", "Q6": "Tidak"},
        )
    for i in range(1, 3):
        pt = create_participant_with_enrollment(
            actor=admin, full_name=f"Siswa Ringan {i}", school=school, grade=8, dob=datetime.date(2012, 5, 10)
        )
        record_screening_encounter(
            actor=admin, participant=pt, school=school, period=period, screening_date=datetime.date(2026, 11, 10),
            consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            respondent_type=ScreeningRecord.RespondentType.SELF,
            raw_responses={"Q1": "Ya", "Q2": "Tidak", "Q3": "Tidak", "Q4": "Tidak", "Q5": "Tidak", "Q6": "Tidak", "Q8": "Ya"},
        )

    # Saved template CRUD + role guard
    with pytest.raises(PermissionDenied):
        save_report_template(user=nakes, name="Ilegal", dataset_type=DatasetType.PARTICIPANTS, selected_columns=["sijara_id", "nik"])
    tpl = save_report_template(user=nakes, name="Laporan Standar", dataset_type=DatasetType.SCREENING_RESULTS, selected_columns=["sijara_id", "school_name", "anxiety_category"])
    dup = duplicate_report_template(user=nakes, template=tpl)
    assert "(Salinan)" in dup.name
    delete_report_template(user=nakes, template=dup)

    # Generate CSV (standard by NAKES), XLSX (sensitive by PJ_KESWA), and PDF (standard by ADMIN)
    run_csv = generate_report_run(
        actor=nakes, report_name="Hasil Standar", dataset_type=DatasetType.SCREENING_RESULTS,
        export_format=ReportRun.ExportFormat.CSV,
    )
    assert run_csv.report_code.startswith("RPT-")
    assert run_csv.is_simulation_data is True
    csv_bytes, _, _ = read_report_run_file(user=nakes, report_run=run_csv)
    csv_text = csv_bytes.decode("utf-8-sig")
    assert SIMULATION_REPORT_LABEL in csv_text
    assert "'=HYPERLINK Siswa 1" in csv_text  # Formula injection neutralized
    assert "3174060101120001" not in csv_text  # NIK excluded from standard export

    # Immutability of completed ReportRun
    run_csv.report_name = "Diubah Secara Ilegal"
    with pytest.raises(ValidationError):
        run_csv.save()
    run_csv.refresh_from_db()

    # Sensitive XLSX requires justification & ADMIN/PJ_KESWA
    with pytest.raises(PermissionDenied):
        generate_report_run(
            actor=nakes, report_name="Sensitif Nakes", dataset_type=DatasetType.PARTICIPANTS,
            export_format=ReportRun.ExportFormat.XLSX, include_sensitive=True, justification="Tidak berwenang",
        )
    run_xlsx = generate_report_run(
        actor=pj, report_name="Peserta Sensitif", dataset_type=DatasetType.PARTICIPANTS,
        export_format=ReportRun.ExportFormat.XLSX, selected_columns=["sijara_id", "full_name", "nik"],
        include_sensitive=True, justification="Audit resmi PJ Keswa",
    )
    xlsx_bytes, _, _ = read_report_run_file(user=pj, report_run=run_xlsx)
    wb = load_workbook(io.BytesIO(xlsx_bytes))
    assert wb.active.cell(1, 1).value == SIMULATION_REPORT_LABEL
    wb.close()

    # NAKES and GURU blocked from downloading sensitive ReportRun
    with pytest.raises(PermissionDenied):
        read_report_run_file(user=nakes, report_run=run_xlsx)
    with pytest.raises(PermissionDenied):
        read_report_run_file(user=guru, report_run=run_csv)

    # PDF generation & structural verification via pypdf
    run_pdf = generate_report_run(
        actor=admin, report_name="Ringkasan PDF", dataset_type=DatasetType.SCREENING_RESULTS,
        export_format=ReportRun.ExportFormat.PDF,
    )
    pdf_bytes, _, _ = read_report_run_file(user=admin, report_run=run_pdf)
    reader = PdfReader(io.BytesIO(pdf_bytes))
    assert len(reader.pages) >= 1
    assert "DATA SIMULASI" in (reader.pages[0].extract_text() or "")

    # HTTP route checks for Puskesmas staff vs GURU
    client.force_login(admin)
    for url in (
        reverse("analytics:master_dashboard"),
        reverse("analytics:coverage"),
        reverse("analytics:risk_cases"),
        reverse("analytics:data_quality"),
        reverse("analytics:report_builder"),
        reverse("analytics:report_center"),
        reverse("analytics:download_report", args=[run_csv.id]),
    ):
        assert client.get(url).status_code == 200

    client.force_login(guru)
    for url in (
        reverse("analytics:master_dashboard"),
        reverse("analytics:coverage"),
        reverse("analytics:risk_cases"),
        reverse("analytics:report_builder"),
        reverse("analytics:download_report", args=[run_csv.id]),
    ):
        assert client.get(url).status_code == 403

    # Teacher Dashboard displays backend n<5 + complementary suppression & simulation label
    t_an = get_teacher_school_analytics(user=guru)
    assert t_an["anxiety_suppressed"]["RINGAN"]["suppressed"] is True
    assert t_an["anxiety_suppressed"]["NORMAL"]["complementary"] is True
    resp_guru = client.get(reverse("accounts:guru_dashboard"))
    assert resp_guru.status_code == 200
    guru_html = resp_guru.content.decode("utf-8")
    assert SIMULATION_REPORT_LABEL in guru_html
    assert SUPPRESSED_LABEL in html.unescape(guru_html)
    assert "vendor/chartjs/chart.umd.min.js" in guru_html


@pytest.mark.django_db
def test_p05_synthetic_performance_benchmark(tmp_path, settings):
    """Benchmark ORM aggregation & CSV export on 150 synthetic records across 3 schools."""
    settings.PRIVATE_STORAGE_ROOT = tmp_path / "private_storage"
    admin = _make_user("admin.perf@sijara.local", User.Role.ADMIN)
    period = _make_period("PERF-2026", "Benchmark 2026", 11)
    schools = [
        School.objects.create(name=f"Sekolah Benchmark {i}", level=School.Level.SMP, kelurahan=f"Kelurahan {i}")
        for i in range(1, 4)
    ]
    for s in schools:
        TargetSet.objects.create(school=s, period=period, mode=TargetSet.Mode.AGGREGATE, target_count=50)

    from apps.participants.models import Enrollment, Participant, ScreeningRecord
    participants = [
        Participant(full_name=f"Peserta Perf {i}", normalized_name=f"peserta perf {i}", age_years=13)
        for i in range(150)
    ]
    for idx, pt in enumerate(participants, start=1):
        pt.sijara_id = f"SIJARA-9{idx:04d}"
    Participant.objects.bulk_create(participants)
    Enrollment.objects.bulk_create([
        Enrollment(participant=pt, school=schools[i % 3], grade=8, is_current=True)
        for i, pt in enumerate(participants)
    ])
    ScreeningRecord.objects.bulk_create([
        ScreeningRecord(
            screening_code=f"SCR-9{i:04d}",
            participant=pt,
            school=schools[i % 3],
            period=period,
            screening_date=datetime.date(2026, 11, 15),
            raw_responses={"q1": "Tidak", "q2": "Tidak", "q3": "Tidak", "q4": "Tidak", "q5": "Tidak", "q6": "Tidak"},
        )
        for i, pt in enumerate(participants, start=1)
    ])

    t0 = time.perf_counter()
    cov = compute_screening_coverage(user=admin, period_id=str(period.id))
    t1 = time.perf_counter()
    run = generate_report_run(
        actor=admin, report_name="Benchmark 150", dataset_type=DatasetType.SCREENING_RECORDS,
        export_format=ReportRun.ExportFormat.CSV,
    )
    t2 = time.perf_counter()
    assert cov["total_unique_screened"] == 150
    assert run.record_count == 150
    assert (t1 - t0) < 2.0
    assert (t2 - t1) < 2.0
