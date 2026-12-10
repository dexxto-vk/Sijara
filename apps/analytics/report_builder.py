"""Instrument-agnostic Custom Report Builder supporting 9 datasets, dynamic instrument questions, combined filters, and saved templates."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from apps.accounts.models import User
from apps.analytics.models import DatasetType, DenominatorSource, ReportTemplate
from apps.analytics.permissions import (
    SENSITIVE_FIELD_KEYS,
    can_export_sensitive_analytics,
    require_puskesmas_analytics,
    validate_fields_for_role,
)
from apps.audit.services import record_audit
from apps.cases.models import FollowUpCase, ReferralRecord
from apps.documentation.models import FollowUpRecord
from apps.imports.services import sanitize_csv_cell
from apps.participants.models import Participant, ReportingPeriod, ScreeningRecord, TargetSet
from apps.participants.normalizers import parse_flexible_date
from apps.schools.models import School
from apps.screening.models import AlgorithmVersion, RiskIndicator, ScreeningResult

DATASET_FIELDS: dict[str, dict[str, str]] = {
    DatasetType.SCHOOLS: {
        "name": "Nama Sekolah",
        "npsn": "NPSN",
        "level": "Jenjang",
        "kelurahan": "Kelurahan",
        "kecamatan": "Kecamatan",
        "active": "Status Aktif",
    },
    DatasetType.PARTICIPANTS: {
        "sijara_id": "ID SIJARA",
        "full_name": "Nama Peserta",
        "school_name": "Sekolah",
        "grade": "Kelas",
        "age_years": "Usia",
        "sex": "Jenis Kelamin",
        "kelurahan": "Kelurahan",
        "nik": "NIK (Sensitif - Dekripsi Resmi)",
    },
    DatasetType.TARGETS: {
        "school_name": "Sekolah",
        "period_label": "Periode Pelaporan",
        "instrument_code": "Instrumen",
        "mode": "Sumber Sasaran",
        "grade": "Kelas",
        "effective_target_count": "Jumlah Sasaran",
    },
    DatasetType.SCREENING_RECORDS: {
        "screening_code": "Kode Skrining",
        "sijara_id": "ID SIJARA",
        "participant_name": "Nama Peserta",
        "school_name": "Sekolah",
        "grade": "Kelas",
        "screening_date": "Tanggal Skrining",
        "period_label": "Periode Pelaporan",
        "instrument_code": "Instrumen",
        "consent_status": "Status Persetujuan",
        "nik": "NIK (Sensitif - Dekripsi Resmi)",
    },
    DatasetType.SCREENING_RESULTS: {
        "screening_code": "Kode Skrining",
        "sijara_id": "ID SIJARA",
        "participant_name": "Nama Peserta",
        "school_name": "Sekolah",
        "screening_date": "Tanggal Skrining",
        "period_label": "Periode Pelaporan",
        "instrument_code": "Instrumen",
        "algorithm_version": "Versi Algoritma",
        "completion_status": "Status Kelengkapan",
        "anxiety_category": "Kategori Ansietas",
        "depression_category": "Kategori Depresi",
        "nik": "NIK (Sensitif - Dekripsi Resmi)",
    },
    DatasetType.RISK_INDICATORS: {
        "screening_code": "Kode Skrining",
        "sijara_id": "ID SIJARA",
        "participant_name": "Nama Peserta",
        "school_name": "Sekolah",
        "screening_date": "Tanggal Skrining",
        "question_code": "Kode Indikator",
        "risk_category": "Kategori Risiko (Sensitif)",
        "priority_status": "Status Prioritas Klinis",
        "original_response": "Respons Asli (Sensitif)",
    },
    DatasetType.FOLLOW_UP_CASES: {
        "case_code": "ID Kasus",
        "sijara_id": "ID SIJARA",
        "participant_name": "Nama Peserta",
        "school_name": "Sekolah",
        "period_label": "Periode Pelaporan",
        "case_created_date": "Tanggal Kasus",
        "status": "Status Kasus",
        "priority": "Prioritas Operasional",
        "assigned_staff": "Staf Penanggung Jawab",
        "nik": "NIK (Sensitif - Dekripsi Resmi)",
        "closure_reason": "Alasan Penutupan / Catatan (Sensitif)",
    },
    DatasetType.FOLLOW_UP_ACTIVITIES: {
        "follow_up_code": "Kode Tindak Lanjut",
        "case_code": "ID Kasus",
        "participant_name": "Nama Peserta",
        "school_name": "Sekolah",
        "activity_date": "Tanggal Kegiatan",
        "activity_type": "Jenis Kegiatan",
        "responsible_staff": "Staf Pelaksana",
        "next_follow_up_date": "Jadwal Berikutnya",
    },
    DatasetType.REFERRALS: {
        "referral_code": "Kode Rujukan",
        "case_code": "ID Kasus",
        "participant_name": "Nama Peserta",
        "school_name": "Sekolah",
        "destination_facility": "Fasilitas Tujuan",
        "referral_date": "Tanggal Rujukan",
        "status": "Status Rujukan",
        "completion_status": "Status Penyelesaian",
    },
}


def get_available_fields(*, user: User, dataset_type: str, instrument_code: str = "") -> dict[str, str]:
    """Return permitted fields for user's role, dynamically appending Instrument question definitions for screening datasets."""
    require_puskesmas_analytics(user)
    base = dict(DATASET_FIELDS.get(dataset_type, {}))

    # Dynamically pull question definitions from configured Instrument / AlgorithmVersion (instrument-agnostic!)
    if dataset_type in {DatasetType.SCREENING_RECORDS, DatasetType.SCREENING_RESULTS} and instrument_code:
        algo = (
            AlgorithmVersion.objects.filter(instrument__code=instrument_code)
            .order_by("-activated_at", "-created_at")
            .first()
        )
        if algo and isinstance(algo.question_definitions, list):
            for q in algo.question_definitions:
                qcode = str(q.get("code", "")).strip().lower()
                qlabel = str(q.get("label", qcode.upper())).strip()
                if qcode:
                    base[f"resp_{qcode}"] = f"Jawaban {qlabel}"

    allow_sensitive = can_export_sensitive_analytics(user)
    filtered = {}
    for k, lbl in base.items():
        raw_q = k.replace("resp_", "")
        is_sens = k in SENSITIVE_FIELD_KEYS or raw_q in SENSITIVE_FIELD_KEYS
        if is_sens and not allow_sensitive:
            continue
        filtered[k] = lbl
    return filtered


def build_report_rows(
    *,
    user: User,
    dataset_type: str,
    selected_columns: list[str] | None = None,
    filters: dict | None = None,
    instrument_code: str = "",
    include_sensitive: bool = False,
    limit: int | None = None,
) -> dict:
    """Extract, filter, and format rows for any of the 9 datasets with RBAC & algorithm version tracking."""
    require_puskesmas_analytics(user)
    if dataset_type == DatasetType.RISK_INDICATORS and not include_sensitive and not can_export_sensitive_analytics(user):
        raise PermissionDenied("Hanya Administrator dan PJ Keswa yang dapat mengekspor dataset Indikator Risiko detail.")

    avail = get_available_fields(user=user, dataset_type=dataset_type, instrument_code=instrument_code)
    if selected_columns:
        cols = [c for c in selected_columns if c in avail]
    else:
        cols = [
            c for c in avail
            if include_sensitive or (c not in SENSITIVE_FIELD_KEYS and c.replace("resp_", "") not in SENSITIVE_FIELD_KEYS)
        ]

    if not cols:
        raise ValidationError("Minimal satu kolom laporan yang valid harus dipilih.")

    # Check if any selected column is sensitive
    has_sens_col = any(
        c in SENSITIVE_FIELD_KEYS or c.replace("resp_", "") in SENSITIVE_FIELD_KEYS for c in cols
    )
    if has_sens_col and not include_sensitive:
        cols = [
            c for c in cols
            if c not in SENSITIVE_FIELD_KEYS and c.replace("resp_", "") not in SENSITIVE_FIELD_KEYS
        ]
    elif include_sensitive:
        validate_fields_for_role(user, cols, include_sensitive=True)

    flt = filters or {}
    school_id = flt.get("school", "")
    kelurahan = flt.get("kelurahan", "")
    period_id = flt.get("period", "")
    grade = flt.get("grade", "")
    status = flt.get("status", "")
    staff_id = flt.get("staff", "")
    date_from, _ = parse_flexible_date(flt.get("date_from"))
    date_to, _ = parse_flexible_date(flt.get("date_to"))

    headers = [avail[c] for c in cols]
    rows: list[list[str]] = []
    algo_versions_used: set[str] = set()

    def _safe(v) -> str:
        return sanitize_csv_cell("" if v is None else str(v))

    if dataset_type == DatasetType.SCHOOLS:
        qs = School.objects.all().order_by("name")
        if school_id:
            qs = qs.filter(id=school_id)
        if kelurahan:
            qs = qs.filter(kelurahan__icontains=kelurahan)
        if limit:
            qs = qs[:limit]
        for s in qs:
            m = {
                "name": s.name,
                "npsn": s.npsn or "-",
                "level": s.get_level_display(),
                "kelurahan": s.kelurahan or "-",
                "kecamatan": s.kecamatan or "-",
                "active": "Aktif" if s.active else "Nonaktif",
            }
            rows.append([_safe(m.get(c, "")) for c in cols])

    elif dataset_type == DatasetType.PARTICIPANTS:
        qs = Participant.objects.prefetch_related("enrollments__school").all()
        if school_id:
            qs = qs.filter(enrollments__school_id=school_id, enrollments__is_current=True)
        if grade and str(grade).isdigit():
            qs = qs.filter(enrollments__grade=int(grade), enrollments__is_current=True)
        if kelurahan:
            qs = qs.filter(kelurahan__icontains=kelurahan)
        qs = qs.distinct()
        if limit:
            qs = qs[:limit]
        for p in qs:
            enr = next((e for e in p.enrollments.all() if e.is_current), None)
            m = {
                "sijara_id": p.sijara_id,
                "full_name": p.full_name,
                "school_name": enr.school.name if enr else "-",
                "grade": enr.grade if enr and enr.grade else "-",
                "age_years": p.age_years or "-",
                "sex": p.get_sex_display() if p.sex else "-",
                "kelurahan": p.kelurahan or "-",
                "nik": (p.get_nik() or "") if include_sensitive else "",
            }
            rows.append([_safe(m.get(c, "")) for c in cols])

    elif dataset_type == DatasetType.TARGETS:
        qs = TargetSet.objects.select_related("school", "period").all()
        if school_id:
            qs = qs.filter(school_id=school_id)
        if period_id:
            qs = qs.filter(period_id=period_id)
        if instrument_code:
            qs = qs.filter(instrument_code=instrument_code)
        if limit:
            qs = qs[:limit]
        for t in qs:
            m = {
                "school_name": t.school.name,
                "period_label": t.period.label,
                "instrument_code": t.instrument_code,
                "mode": t.get_mode_display(),
                "grade": t.grade or "Semua",
                "effective_target_count": t.effective_target_count,
            }
            rows.append([_safe(m.get(c, "")) for c in cols])

    elif dataset_type == DatasetType.SCREENING_RECORDS:
        # P09-01: Exclude DECLINED consent records from operational screening exports.
        qs = (
            ScreeningRecord.objects.exclude(consent_status=ScreeningRecord.ConsentStatus.DECLINED)
            .select_related("participant", "school", "period")
            .prefetch_related("participant__enrollments__school")
        )
        if school_id:
            qs = qs.filter(school_id=school_id)
        if period_id:
            qs = qs.filter(period_id=period_id)
        if instrument_code:
            qs = qs.filter(instrument_code=instrument_code)
        if date_from:
            qs = qs.filter(screening_date__gte=date_from)
        if date_to:
            qs = qs.filter(screening_date__lte=date_to)
        if limit:
            qs = qs[:limit]
        for r in qs:
            enr = next((e for e in r.participant.enrollments.all() if e.is_current), None)
            raw = r.raw_responses or {}
            m = {
                "screening_code": r.screening_code,
                "sijara_id": r.participant.sijara_id,
                "participant_name": r.participant.full_name,
                "school_name": r.school.name,
                "grade": enr.grade if enr and enr.grade else "-",
                "screening_date": r.screening_date.strftime("%d/%m/%Y"),
                "period_label": r.period.label,
                "instrument_code": r.instrument_code,
                "consent_status": r.get_consent_status_display(),
                "nik": (r.participant.get_nik() or "") if include_sensitive else "",
            }
            for c in cols:
                if c.startswith("resp_"):
                    qcode = c[5:]
                    m[c] = raw.get(qcode, raw.get(qcode.upper(), ""))
            rows.append([_safe(m.get(c, "")) for c in cols])

    elif dataset_type == DatasetType.SCREENING_RESULTS:
        # P09-01: Exclude DECLINED screenings from operational exports while preserving historical DB retention
        qs = (
            ScreeningResult.objects.filter(
                is_latest=True,
                screening__consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
            )
            .select_related(
                "screening", "screening__participant", "screening__school", "screening__period",
                "algorithm_version", "algorithm_version__instrument",
            )
        )
        if school_id:
            qs = qs.filter(screening__school_id=school_id)
        if period_id:
            qs = qs.filter(screening__period_id=period_id)
        if instrument_code:
            qs = qs.filter(algorithm_version__instrument__code=instrument_code)
        if date_from:
            qs = qs.filter(screening__screening_date__gte=date_from)
        if date_to:
            qs = qs.filter(screening__screening_date__lte=date_to)
        if limit:
            qs = qs[:limit]
        for res in qs:
            av_lbl = f"{res.algorithm_version.instrument.code} {res.algorithm_version.version_number}"
            algo_versions_used.add(av_lbl)
            raw = res.screening.raw_responses or {}
            m = {
                "screening_code": res.screening.screening_code,
                "sijara_id": res.screening.participant.sijara_id,
                "participant_name": res.screening.participant.full_name,
                "school_name": res.screening.school.name,
                "screening_date": res.screening.screening_date.strftime("%d/%m/%Y"),
                "period_label": res.screening.period.label,
                "instrument_code": res.algorithm_version.instrument.code,
                "algorithm_version": av_lbl,
                "completion_status": res.get_completion_status_display(),
                "anxiety_category": res.get_anxiety_category_display(),
                "depression_category": res.get_depression_category_display(),
                "nik": (res.screening.participant.get_nik() or "") if include_sensitive else "",
            }
            for c in cols:
                if c.startswith("resp_"):
                    qcode = c[5:]
                    m[c] = raw.get(qcode, raw.get(qcode.upper(), ""))
            rows.append([_safe(m.get(c, "")) for c in cols])

    elif dataset_type == DatasetType.RISK_INDICATORS:
        qs = RiskIndicator.objects.filter(
            result__is_latest=True,
            screening__consent_status=ScreeningRecord.ConsentStatus.OBTAINED,
        ).select_related(
            "screening", "screening__participant", "screening__school", "algorithm_version__instrument"
        )
        if school_id:
            qs = qs.filter(screening__school_id=school_id)
        if period_id:
            qs = qs.filter(screening__period_id=period_id)
        if limit:
            qs = qs[:limit]
        for ri in qs:
            algo_versions_used.add(f"{ri.algorithm_version.instrument.code} {ri.algorithm_version.version_number}")
            m = {
                "screening_code": ri.screening.screening_code,
                "sijara_id": ri.screening.participant.sijara_id,
                "participant_name": ri.screening.participant.full_name,
                "school_name": ri.screening.school.name,
                "screening_date": ri.screening.screening_date.strftime("%d/%m/%Y"),
                "question_code": ri.question_code.upper(),
                "risk_category": ri.risk_category if include_sensitive else "",
                "priority_status": ri.priority_status,
                "original_response": ri.original_response if include_sensitive else "",
            }
            rows.append([_safe(m.get(c, "")) for c in cols])

    elif dataset_type == DatasetType.FOLLOW_UP_CASES:
        qs = FollowUpCase.objects.select_related("participant", "school", "reporting_period", "assigned_staff")
        if school_id:
            qs = qs.filter(school_id=school_id)
        if period_id:
            qs = qs.filter(reporting_period_id=period_id)
        if status:
            qs = qs.filter(status=status)
        if staff_id:
            qs = qs.filter(assigned_staff_id=staff_id)
        if date_from:
            qs = qs.filter(case_created_date__gte=date_from)
        if date_to:
            qs = qs.filter(case_created_date__lte=date_to)
        if limit:
            qs = qs[:limit]
        for c_obj in qs:
            m = {
                "case_code": c_obj.case_code,
                "sijara_id": c_obj.participant.sijara_id,
                "participant_name": c_obj.participant.full_name,
                "school_name": c_obj.school.name,
                "period_label": c_obj.reporting_period.label,
                "case_created_date": c_obj.case_created_date.strftime("%d/%m/%Y"),
                "status": c_obj.get_status_display(),
                "priority": c_obj.get_priority_display(),
                "assigned_staff": c_obj.assigned_staff.full_name if c_obj.assigned_staff else "Belum ditugaskan",
                "nik": (c_obj.participant.get_nik() or "") if include_sensitive else "",
                "closure_reason": (c_obj.closure_reason or c_obj.initial_notes) if include_sensitive else "",
            }
            rows.append([_safe(m.get(c, "")) for c in cols])

    elif dataset_type == DatasetType.FOLLOW_UP_ACTIVITIES:
        qs = FollowUpRecord.objects.select_related("case", "case__participant", "case__school", "responsible_staff")
        if school_id:
            qs = qs.filter(case__school_id=school_id)
        if period_id:
            qs = qs.filter(case__reporting_period_id=period_id)
        if limit:
            qs = qs[:limit]
        for fu in qs:
            m = {
                "follow_up_code": fu.follow_up_code,
                "case_code": fu.case.case_code,
                "participant_name": fu.case.participant.full_name,
                "school_name": fu.case.school.name,
                "activity_date": fu.activity_date.strftime("%d/%m/%Y"),
                "activity_type": fu.get_activity_type_display(),
                "responsible_staff": fu.responsible_staff.full_name if fu.responsible_staff else "-",
                "next_follow_up_date": fu.next_follow_up_date.strftime("%d/%m/%Y") if fu.next_follow_up_date else "-",
            }
            rows.append([_safe(m.get(c, "")) for c in cols])

    elif dataset_type == DatasetType.REFERRALS:
        qs = ReferralRecord.objects.select_related("case", "case__participant", "case__school")
        if school_id:
            qs = qs.filter(case__school_id=school_id)
        if period_id:
            qs = qs.filter(case__reporting_period_id=period_id)
        if status:
            qs = qs.filter(status=status)
        if limit:
            qs = qs[:limit]
        for rf in qs:
            m = {
                "referral_code": rf.referral_code,
                "case_code": rf.case.case_code,
                "participant_name": rf.case.participant.full_name,
                "school_name": rf.case.school.name,
                "destination_facility": rf.destination_facility,
                "referral_date": rf.referral_date.strftime("%d/%m/%Y"),
                "status": rf.get_status_display(),
                "completion_status": rf.completion_status,
            }
            rows.append([_safe(m.get(c, "")) for c in cols])

    period_label = "Semua Periode"
    if period_id:
        pr = ReportingPeriod.objects.filter(id=period_id).first()
        if pr:
            period_label = pr.label

    return {
        "dataset_type": dataset_type,
        "columns": cols,
        "headers": headers,
        "rows": rows,
        "record_count": len(rows),
        "reporting_period_label": period_label,
        "algorithm_versions": sorted(algo_versions_used),
    }


@transaction.atomic
def save_report_template(
    *,
    user: User,
    name: str,
    dataset_type: str,
    selected_columns: list[str],
    filters: dict | None = None,
    denominator_source: str = DenominatorSource.AUTO_INDIVIDUAL_FIRST,
    instrument_code: str = "",
    description: str = "",
    is_shared: bool = False,
) -> ReportTemplate:
    validate_fields_for_role(user, selected_columns, include_sensitive=False)
    if not (name or "").strip():
        raise ValidationError("Nama template laporan wajib diisi.")
    tpl = ReportTemplate.objects.create(
        name=name.strip(),
        description=(description or "").strip(),
        dataset_type=dataset_type,
        selected_columns=selected_columns,
        filters=filters or {},
        denominator_source=denominator_source,
        instrument_code=instrument_code,
        is_shared=bool(is_shared) and user.role in {User.Role.ADMIN, User.Role.PJ_KESWA},
        created_by=user,
    )
    record_audit(
        actor=user,
        action="analytics.template_saved",
        object_type="ReportTemplate",
        object_id=tpl.id,
        summary=f"Menyimpan template laporan '{tpl.name}' ({tpl.dataset_type})",
    )
    return tpl


@transaction.atomic
def duplicate_report_template(*, user: User, template: ReportTemplate) -> ReportTemplate:
    validate_fields_for_role(user, template.selected_columns, include_sensitive=False)
    return save_report_template(
        user=user,
        name=f"{template.name} (Salinan)",
        dataset_type=template.dataset_type,
        selected_columns=list(template.selected_columns),
        filters=dict(template.filters),
        denominator_source=template.denominator_source,
        instrument_code=template.instrument_code,
        description=template.description,
        is_shared=False,
    )


@transaction.atomic
def delete_report_template(*, user: User, template: ReportTemplate):
    require_puskesmas_analytics(user)
    if template.created_by_id != user.id and not user.is_admin_role:
        raise PermissionDenied("Anda hanya dapat menghapus template laporan milik Anda sendiri.")
    name = template.name
    tid = template.id
    template.delete()
    record_audit(
        actor=user,
        action="analytics.template_deleted",
        object_type="ReportTemplate",
        object_id=tid,
        summary=f"Menghapus template laporan '{name}'",
    )
