"""Case Management services: case creation, status workflow, priority review, assignment, reopening, and referrals."""
import datetime

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.services import record_audit
from apps.cases.models import (
    CaseAssignmentHistory,
    CaseStatusTransition,
    FollowUpCase,
    ReferralRecord,
    SchoolSupportAuthorization,
)
from apps.notifications.models import Notification
from apps.notifications.services import notify_role, notify_user
from apps.participants.models import Participant, ReportingPeriod, ScreeningRecord
from apps.schools.models import School
from apps.screening.models import ScreeningResult
from apps.screening.services import normalize_binary_answer

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    FollowUpCase.Status.NEW: {
        FollowUpCase.Status.PENDING_REVIEW,
        FollowUpCase.Status.UNDER_ASSESSMENT,
        FollowUpCase.Status.CANCELLED,
    },
    FollowUpCase.Status.PENDING_REVIEW: {
        FollowUpCase.Status.UNDER_ASSESSMENT,
        FollowUpCase.Status.FOLLOW_UP_IN_PROGRESS,
        FollowUpCase.Status.WAITING_FOR_FAMILY,
        FollowUpCase.Status.REFERRED,
        FollowUpCase.Status.CANCELLED,
    },
    FollowUpCase.Status.UNDER_ASSESSMENT: {
        FollowUpCase.Status.FOLLOW_UP_IN_PROGRESS,
        FollowUpCase.Status.WAITING_FOR_FAMILY,
        FollowUpCase.Status.REFERRED,
        FollowUpCase.Status.COMPLETED,
        FollowUpCase.Status.CLOSED,
        FollowUpCase.Status.CANCELLED,
    },
    FollowUpCase.Status.FOLLOW_UP_IN_PROGRESS: {
        FollowUpCase.Status.UNDER_ASSESSMENT,
        FollowUpCase.Status.WAITING_FOR_FAMILY,
        FollowUpCase.Status.REFERRED,
        FollowUpCase.Status.WAITING_FOR_REFERRAL_RESULT,
        FollowUpCase.Status.COMPLETED,
        FollowUpCase.Status.CLOSED,
        FollowUpCase.Status.CANCELLED,
    },
    FollowUpCase.Status.WAITING_FOR_FAMILY: {
        FollowUpCase.Status.UNDER_ASSESSMENT,
        FollowUpCase.Status.FOLLOW_UP_IN_PROGRESS,
        FollowUpCase.Status.REFERRED,
        FollowUpCase.Status.COMPLETED,
        FollowUpCase.Status.CLOSED,
        FollowUpCase.Status.CANCELLED,
    },
    FollowUpCase.Status.REFERRED: {
        FollowUpCase.Status.WAITING_FOR_REFERRAL_RESULT,
        FollowUpCase.Status.FOLLOW_UP_IN_PROGRESS,
        FollowUpCase.Status.COMPLETED,
        FollowUpCase.Status.CLOSED,
    },
    FollowUpCase.Status.WAITING_FOR_REFERRAL_RESULT: {
        FollowUpCase.Status.FOLLOW_UP_IN_PROGRESS,
        FollowUpCase.Status.REFERRED,
        FollowUpCase.Status.COMPLETED,
        FollowUpCase.Status.CLOSED,
    },
    FollowUpCase.Status.COMPLETED: {
        FollowUpCase.Status.CLOSED,
    },
    FollowUpCase.Status.CLOSED: set(),
    FollowUpCase.Status.CANCELLED: set(),
}


def _require_healthcare_staff(actor: User):
    if not actor or not getattr(actor, "is_authenticated", False) or not actor.is_puskesmas_staff:
        raise PermissionDenied("Hanya staf Puskesmas berwenang (Admin, PJ Keswa, Nakes) yang dapat mengelola kasus.")


def _assert_case_not_archived(case: FollowUpCase):
    if case.is_archived:
        raise ValidationError(
            f"Kasus {case.case_code} berstatus diarsipkan (read-only). "
            "Pulihkan arsip melalui modul Retensi & Arsip sebelum melakukan perubahan."
        )


def _build_q7_q11_snapshot(raw_responses: dict | None) -> tuple[dict, bool]:
    """Preserve positive, negative, missing, and invalid states for Q7-Q11 without making clinical diagnoses."""
    raw = raw_responses or {}
    snap = {}
    has_q8_q10_positive = False
    for idx in range(7, 12):
        key = f"q{idx}"
        raw_val = raw.get(key)
        if raw_val is None:
            raw_val = raw.get(key.upper())
        norm = normalize_binary_answer(raw_val)
        if norm == "Ya":
            state = "POSITIVE"
            if idx in (8, 9, 10):
                has_q8_q10_positive = True
        elif norm == "Tidak":
            state = "NEGATIVE"
        elif norm == "INVALID":
            state = "INVALID"
        else:
            state = "MISSING"
        snap[key] = {"raw": "" if raw_val is None else str(raw_val), "state": state}
    return snap, has_q8_q10_positive


@transaction.atomic
def create_case_from_screening(
    *,
    actor: User,
    screening: ScreeningRecord,
    allow_additional_episode: bool = False,
    additional_episode_reason: str = "",
    assigned_staff: User | None = None,
    notes: str = "",
) -> FollowUpCase:
    """Create one primary FollowUpCase linked to ScreeningRecord & ScreeningResult, preventing accidental duplicates."""
    _require_healthcare_staff(actor)

    screening = ScreeningRecord.objects.select_for_update().get(pk=screening.pk)
    existing_count = FollowUpCase.objects.filter(source_screening=screening).count()
    if existing_count > 0:
        if not allow_additional_episode:
            raise ValidationError(
                f"Kasus tindak lanjut untuk skrining {screening.screening_code} sudah ada. "
                "Gunakan alur episode tambahan berizin dengan alasan eksplisit jika diperlukan."
            )
        if not (additional_episode_reason or "").strip():
            raise ValidationError("Alasan episode tindak lanjut tambahan wajib diisi.")

    latest_result = ScreeningResult.objects.filter(screening=screening, is_latest=True).select_related(
        "algorithm_version"
    ).first()

    q7_q11_snap, safety_flag = _build_q7_q11_snapshot(screening.raw_responses)
    risk_indicators = list(latest_result.risk_indicators.all()) if latest_result else []
    if any(ri.question_code.lower() in {"q8", "q9", "q10"} for ri in risk_indicators):
        safety_flag = True

    category = (
        FollowUpCase.Category.RISK_INDICATOR_REVIEW
        if risk_indicators
        else FollowUpCase.Category.SCREENING_FOLLOW_UP
    )

    if assigned_staff is not None and not assigned_staff.is_puskesmas_staff:
        raise ValidationError("Penanggung jawab kasus harus merupakan staf Puskesmas yang aktif.")

    case = FollowUpCase.objects.create(
        participant=screening.participant,
        school=screening.school,
        source_screening=screening,
        source_result=latest_result,
        reporting_period=screening.period,
        source_algorithm_version_label=(
            f"{latest_result.algorithm_version.instrument.code} {latest_result.algorithm_version.version_number}"
            if latest_result
            else ""
        ),
        source_anxiety_category=latest_result.anxiety_category if latest_result else "",
        source_depression_category=latest_result.depression_category if latest_result else "",
        source_q7_q11_snapshot=q7_q11_snap,
        safety_assessment_flag=safety_flag,
        requires_human_priority_review=True,
        case_category=category,
        status=FollowUpCase.Status.PENDING_REVIEW,
        priority=FollowUpCase.Priority.UNASSIGNED_REVIEW,
        assigned_staff=assigned_staff,
        initial_notes=(notes or "").strip(),
        episode_number=existing_count + 1,
        additional_episode_reason=(additional_episode_reason or "").strip(),
        created_by=actor,
        updated_by=actor,
    )
    if risk_indicators:
        case.linked_risk_indicators.set(risk_indicators)

    CaseStatusTransition.objects.create(
        case=case,
        previous_status=FollowUpCase.Status.NEW,
        new_status=FollowUpCase.Status.PENDING_REVIEW,
        changed_by=actor,
        reason=(
            f"Episode tambahan #{case.episode_number}: {case.additional_episode_reason}"
            if existing_count > 0
            else f"Pembukaan kasus dari hasil skrining {screening.screening_code}"
        ),
    )

    if assigned_staff is not None:
        CaseAssignmentHistory.objects.create(
            case=case,
            previous_staff=None,
            new_staff=assigned_staff,
            assigned_by=actor,
            notes="Penugasan awal saat pembukaan kasus.",
        )
        notify_user(
            recipient=assigned_staff,
            category=Notification.Category.CASE_ASSIGNED,
            title=f"Penugasan Kasus Baru {case.case_code}",
            message=f"Anda ditugaskan meninjau kasus {case.case_code} ({case.school.name}).",
            related_case_code=case.case_code,
            action_url=f"/kasus/{case.id}/",
        )
    else:
        notify_role(
            role=User.Role.PJ_KESWA,
            category=Notification.Category.CASE_REVIEW_REQUIRED,
            title=f"Kasus Baru Menunggu Peninjauan {case.case_code}",
            message=f"Kasus {case.case_code} ({case.school.name}) menunggu penilaian prioritas staf.",
            related_case_code=case.case_code,
            action_url=f"/kasus/{case.id}/",
            exclude_user=actor,
        )

    record_audit(
        actor=actor,
        action="case.created_from_screening",
        object_type="FollowUpCase",
        object_id=case.id,
        summary=(
            f"Membuka kasus {case.case_code} (Episode #{case.episode_number}) "
            f"dari skrining {screening.screening_code} untuk {screening.participant.sijara_id}"
        ),
    )
    return case


@transaction.atomic
def create_manual_case(
    *,
    actor: User,
    participant: Participant,
    school: School,
    period: ReportingPeriod,
    case_category: str = FollowUpCase.Category.MANUAL_REFERRAL,
    initial_notes: str = "",
    assigned_staff: User | None = None,
    next_follow_up_date: datetime.date | None = None,
) -> FollowUpCase:
    _require_healthcare_staff(actor)
    if assigned_staff is not None and not assigned_staff.is_puskesmas_staff:
        raise ValidationError("Penanggung jawab kasus harus merupakan staf Puskesmas yang aktif.")

    participant = Participant.objects.select_for_update().get(pk=participant.pk)
    existing_for_participant = FollowUpCase.objects.filter(participant=participant).count()
    case = FollowUpCase.objects.create(
        participant=participant,
        school=school,
        reporting_period=period,
        case_category=case_category,
        status=FollowUpCase.Status.PENDING_REVIEW,
        priority=FollowUpCase.Priority.UNASSIGNED_REVIEW,
        requires_human_priority_review=True,
        assigned_staff=assigned_staff,
        next_follow_up_date=next_follow_up_date,
        initial_notes=(initial_notes or "").strip(),
        episode_number=existing_for_participant + 1,
        created_by=actor,
        updated_by=actor,
    )
    CaseStatusTransition.objects.create(
        case=case,
        previous_status=FollowUpCase.Status.NEW,
        new_status=FollowUpCase.Status.PENDING_REVIEW,
        changed_by=actor,
        reason="Pembukaan kasus manual oleh staf Puskesmas.",
    )
    if assigned_staff is not None:
        CaseAssignmentHistory.objects.create(
            case=case,
            previous_staff=None,
            new_staff=assigned_staff,
            assigned_by=actor,
            notes="Penugasan awal kasus manual.",
        )
        notify_user(
            recipient=assigned_staff,
            category=Notification.Category.CASE_ASSIGNED,
            title=f"Penugasan Kasus Baru {case.case_code}",
            message=f"Anda ditugaskan meninjau kasus {case.case_code} ({case.school.name}).",
            related_case_code=case.case_code,
            action_url=f"/kasus/{case.id}/",
        )
    record_audit(
        actor=actor,
        action="case.created_manual",
        object_type="FollowUpCase",
        object_id=case.id,
        summary=f"Membuka kasus manual {case.case_code} untuk {participant.sijara_id}",
    )
    return case


@transaction.atomic
def assign_case_priority(*, actor: User, case: FollowUpCase, priority: str, reason: str) -> FollowUpCase:
    _require_healthcare_staff(actor)
    locked = FollowUpCase.objects.select_for_update().get(pk=case.pk)
    _assert_case_not_archived(locked)
    valid = {FollowUpCase.Priority.ROUTINE, FollowUpCase.Priority.PRIORITY, FollowUpCase.Priority.URGENT}
    if priority not in valid:
        raise ValidationError("Prioritas operasional harus Rutin, Prioritas, atau Mendesak.")
    if not (reason or "").strip():
        raise ValidationError("Alasan penetapan prioritas wajib diisi oleh staf.")

    case.priority = priority
    case.priority_assigned_by = actor
    case.priority_assigned_at = timezone.now()
    case.priority_reason = reason.strip()[:255]
    case.requires_human_priority_review = False
    case.updated_by = actor
    case.save(
        update_fields=[
            "priority",
            "priority_assigned_by",
            "priority_assigned_at",
            "priority_reason",
            "requires_human_priority_review",
            "updated_by",
            "updated_at",
        ]
    )
    record_audit(
        actor=actor,
        action="case.priority_assigned",
        object_type="FollowUpCase",
        object_id=case.id,
        summary=f"Menetapkan prioritas {case.get_priority_display()} pada {case.case_code}",
    )
    return case


@transaction.atomic
def assign_case_staff(*, actor: User, case: FollowUpCase, new_staff: User | None, notes: str = "") -> FollowUpCase:
    _require_healthcare_staff(actor)
    locked = FollowUpCase.objects.select_for_update().get(pk=case.pk)
    _assert_case_not_archived(locked)
    if new_staff is not None and not new_staff.is_puskesmas_staff:
        raise ValidationError("Penanggung jawab kasus harus merupakan staf Puskesmas yang disetujui.")

    prev = case.assigned_staff
    case.assigned_staff = new_staff
    case.updated_by = actor
    case.save(update_fields=["assigned_staff", "updated_by", "updated_at"])

    CaseAssignmentHistory.objects.create(
        case=case,
        previous_staff=prev,
        new_staff=new_staff,
        assigned_by=actor,
        notes=(notes or "").strip(),
    )
    if new_staff is not None:
        cat = Notification.Category.CASE_REASSIGNED if prev is not None else Notification.Category.CASE_ASSIGNED
        notify_user(
            recipient=new_staff,
            category=cat,
            title=f"{'Pengalihan' if prev else 'Penugasan'} Kasus {case.case_code}",
            message=f"Kasus {case.case_code} ({case.school.name}) kini ditugaskan kepada Anda.",
            related_case_code=case.case_code,
            action_url=f"/kasus/{case.id}/",
        )
    record_audit(
        actor=actor,
        action="case.assigned" if prev is None else "case.reassigned",
        object_type="FollowUpCase",
        object_id=case.id,
        summary=f"Penugasan {case.case_code} -> {new_staff.full_name if new_staff else 'Belum ditugaskan'}",
    )
    return case


@transaction.atomic
def transition_case_status(
    *,
    actor: User,
    case: FollowUpCase,
    new_status: str,
    reason: str,
    related_follow_up_code: str = "",
) -> FollowUpCase:
    _require_healthcare_staff(actor)
    locked = FollowUpCase.objects.select_for_update().get(pk=case.pk)
    _assert_case_not_archived(locked)
    if not (reason or "").strip():
        raise ValidationError("Alasan perubahan status kasus wajib diisi.")

    prev = case.status
    if new_status == prev:
        raise ValidationError("Status baru sama dengan status saat ini.")
    allowed = ALLOWED_TRANSITIONS.get(prev, set())
    if new_status not in allowed:
        raise ValidationError(
            f"Transisi status dari {case.get_status_display()} ke {new_status} tidak diperbolehkan."
        )

    if new_status in {FollowUpCase.Status.COMPLETED, FollowUpCase.Status.CLOSED}:
        if not case.follow_ups.exists():
            raise ValidationError(
                "Kasus tidak dapat ditandai Selesai/Ditutup sebelum minimal 1 dokumentasi tindak lanjut dicatat."
            )
        case.closure_reason = reason.strip()
        case.resolution_date = timezone.localdate()

    case.status = new_status
    case.updated_by = actor
    case.save(update_fields=["status", "closure_reason", "resolution_date", "updated_by", "updated_at"])

    CaseStatusTransition.objects.create(
        case=case,
        previous_status=prev,
        new_status=new_status,
        changed_by=actor,
        reason=reason.strip(),
        related_follow_up_code=related_follow_up_code,
        is_reopen=False,
    )
    record_audit(
        actor=actor,
        action="case.status_changed",
        object_type="FollowUpCase",
        object_id=case.id,
        summary=f"Mengubah status {case.case_code}: {prev} -> {new_status}",
    )
    return case


@transaction.atomic
def reopen_closed_case(
    *,
    actor: User,
    case: FollowUpCase,
    reason: str,
    target_status: str = FollowUpCase.Status.UNDER_ASSESSMENT,
) -> FollowUpCase:
    """Reopen a COMPLETED/CLOSED case with role enforcement and mandatory PJ Keswa notification when reopened by NAKES."""
    _require_healthcare_staff(actor)
    locked = FollowUpCase.objects.select_for_update().get(pk=case.pk)
    _assert_case_not_archived(locked)
    if case.status not in {FollowUpCase.Status.COMPLETED, FollowUpCase.Status.CLOSED}:
        raise ValidationError("Hanya kasus berstatus Selesai atau Ditutup yang dapat dibuka kembali.")
    if not (reason or "").strip():
        raise ValidationError("Alasan pembukaan kembali kasus wajib diisi.")

    if actor.role == User.Role.NAKES:
        if case.assigned_staff_id is not None and case.assigned_staff_id != actor.id:
            raise PermissionDenied(
                "Tenaga Kesehatan hanya dapat membuka kembali kasus yang ditugaskan kepada dirinya."
            )

    prev = case.status
    case.status = target_status
    case.updated_by = actor
    case.save(update_fields=["status", "updated_by", "updated_at"])

    CaseStatusTransition.objects.create(
        case=case,
        previous_status=prev,
        new_status=target_status,
        changed_by=actor,
        reason=reason.strip(),
        is_reopen=True,
    )

    if actor.role == User.Role.NAKES:
        notify_role(
            role=User.Role.PJ_KESWA,
            category=Notification.Category.CASE_REOPENED,
            title=f"Kasus {case.case_code} Dibuka Kembali oleh Nakes",
            message=f"{actor.full_name} membuka kembali kasus tertutup {case.case_code} ({case.school.name}).",
            related_case_code=case.case_code,
            action_url=f"/kasus/{case.id}/",
            exclude_user=actor,
        )
    elif case.assigned_staff and case.assigned_staff_id != actor.id:
        notify_user(
            recipient=case.assigned_staff,
            category=Notification.Category.CASE_REOPENED,
            title=f"Kasus {case.case_code} Dibuka Kembali",
            message=f"Kasus {case.case_code} dibuka kembali oleh {actor.full_name}.",
            related_case_code=case.case_code,
            action_url=f"/kasus/{case.id}/",
        )

    record_audit(
        actor=actor,
        action="case.reopened",
        object_type="FollowUpCase",
        object_id=case.id,
        summary=f"Membuka kembali kasus {case.case_code} ({prev} -> {target_status})",
    )
    return case


@transaction.atomic
def create_referral(
    *,
    actor: User,
    case: FollowUpCase,
    destination_facility: str,
    referral_reason: str,
    referral_date: datetime.date | None = None,
    referring_facility: str = "Puskesmas Kecamatan Cilandak",
    responsible_staff: User | None = None,
    status: str = ReferralRecord.Status.PREPARING,
) -> ReferralRecord:
    _require_healthcare_staff(actor)
    case = FollowUpCase.objects.select_for_update().get(pk=case.pk)
    _assert_case_not_archived(case)
    if not (destination_facility or "").strip():
        raise ValidationError("Fasilitas tujuan rujukan wajib diisi.")
    if not (referral_reason or "").strip():
        raise ValidationError("Alasan rujukan wajib diisi.")

    ref = ReferralRecord.objects.create(
        case=case,
        referring_facility=(referring_facility or "Puskesmas Kecamatan Cilandak").strip(),
        destination_facility=destination_facility.strip(),
        referral_date=referral_date or timezone.localdate(),
        referral_reason=referral_reason.strip(),
        status=status,
        responsible_staff=responsible_staff or actor,
        completion_status="OPEN",
        created_by=actor,
    )
    record_audit(
        actor=actor,
        action="referral.created",
        object_type="ReferralRecord",
        object_id=ref.id,
        summary=f"Mencatat rujukan {ref.referral_code} untuk {case.case_code} ke {ref.destination_facility}",
    )
    return ref


@transaction.atomic
def update_referral_status(
    *,
    actor: User,
    referral: ReferralRecord,
    new_status: str,
    follow_up_result: str = "",
    return_visit_date: datetime.date | None = None,
    mark_family_contacted: bool = False,
    mark_facility_received: bool = False,
) -> ReferralRecord:
    _require_healthcare_staff(actor)
    referral = ReferralRecord.objects.select_related("case").select_for_update().get(pk=referral.pk)
    _assert_case_not_archived(referral.case)
    if new_status not in ReferralRecord.Status.values:
        raise ValidationError("Status rujukan tidak valid.")

    referral.status = new_status
    if mark_family_contacted and referral.family_contacted_at is None:
        referral.family_contacted_at = timezone.now()
    if mark_facility_received and referral.facility_received_at is None:
        referral.facility_received_at = timezone.now()
    if follow_up_result:
        referral.follow_up_result = follow_up_result.strip()
    if return_visit_date is not None:
        referral.return_visit_date = return_visit_date
    if new_status == ReferralRecord.Status.COMPLETED:
        if not referral.follow_up_result:
            raise ValidationError("Hasil tindak lanjut rujukan wajib didokumentasikan sebelum menandai rujukan Selesai.")
        referral.completion_status = "COMPLETED"
    elif new_status == ReferralRecord.Status.CANCELLED:
        referral.completion_status = "CANCELLED"
    else:
        referral.completion_status = "OPEN"

    referral.save()

    if referral.case.assigned_staff and referral.case.assigned_staff_id != actor.id:
        notify_user(
            recipient=referral.case.assigned_staff,
            category=Notification.Category.REFERRAL_UPDATED,
            title=f"Pembaruan Rujukan {referral.referral_code}",
            message=f"Status rujukan {referral.referral_code} pada {referral.case.case_code}: {referral.get_status_display()}.",
            related_case_code=referral.case.case_code,
            action_url=f"/kasus/{referral.case_id}/",
        )

    record_audit(
        actor=actor,
        action="referral.updated",
        object_type="ReferralRecord",
        object_id=referral.id,
        summary=f"Memperbarui rujukan {referral.referral_code} -> {new_status}",
    )
    return referral


@transaction.atomic
def authorize_school_support(
    *,
    actor: User,
    case: FollowUpCase,
    guru_bk_trained_by_puskesmas: bool,
    puskesmas_feasibility_assessed: bool,
    school_capacity_verified: bool,
    assigned_school_counselor: User | None = None,
    sanitized_guidance_notes: str = "",
) -> SchoolSupportAuthorization:
    """
    Issue Puskesmas authorization for Guru BK / school mentoring per Buku Saku Kemenkes 2026 (hal. 7).
    Requires all 3 Puskesmas prerequisites and enforces minimum necessary access (school boundary + sanitized notes only).
    """
    _require_healthcare_staff(actor)
    locked = FollowUpCase.objects.select_for_update().get(pk=case.pk)
    _assert_case_not_archived(locked)
    if not (guru_bk_trained_by_puskesmas and puskesmas_feasibility_assessed and school_capacity_verified):
        raise ValidationError(
            "Otorisasi pendampingan sekolah ditolak: pembinaan Guru BK, penilaian kelayakan Puskesmas, "
            "dan verifikasi kemampuan sekolah wajib terpenuhi (Buku Saku Kemenkes 2026 hal. 7)."
        )
    if assigned_school_counselor is not None:
        from apps.schools.selectors import authorized_school_ids

        if assigned_school_counselor.role != User.Role.GURU or not assigned_school_counselor.is_approved:
            raise ValidationError("Pendamping sekolah yang ditugaskan harus merupakan akun Guru/BK yang disetujui.")
        if (
            assigned_school_counselor.assigned_school_id != locked.school_id
            and locked.school_id not in authorized_school_ids(assigned_school_counselor)
        ):
            raise ValidationError("Pelanggaran batas sekolah: Guru/BK tidak berasal dari sekolah kasus ini.")

    auth = SchoolSupportAuthorization.objects.create(
        case=locked,
        school=locked.school,
        guru_bk_trained_by_puskesmas=True,
        puskesmas_feasibility_assessed=True,
        school_capacity_verified=True,
        status=SchoolSupportAuthorization.Status.AUTHORIZED,
        authorized_by=actor,
        authorized_at=timezone.now(),
        assigned_school_counselor=assigned_school_counselor,
        sanitized_guidance_notes=(sanitized_guidance_notes or "").strip(),
    )
    record_audit(
        actor=actor,
        action="case.school_support_authorized",
        object_type="SchoolSupportAuthorization",
        object_id=auth.id,
        summary=f"Otorisasi pendampingan Guru BK untuk {locked.case_code} ({locked.school.name})",
    )
    return auth


@transaction.atomic
def return_school_support_to_puskesmas(
    *,
    actor: User,
    authorization: SchoolSupportAuthorization,
    reason: str,
) -> SchoolSupportAuthorization:
    """Record return referral from school mentoring back to Puskesmas (Buku Saku Kemenkes 2026 hal. 7 & P09-02)."""
    if not getattr(actor, "is_authenticated", False) or not actor.is_approved:
        raise PermissionDenied("Akses ditolak.")
    if authorization.status not in {
        SchoolSupportAuthorization.Status.AUTHORIZED,
        SchoolSupportAuthorization.Status.MONITORING,
    }:
        raise PermissionDenied("Otorisasi pendampingan tidak dalam status aktif untuk dirujuk kembali.")
    if (
        authorization.case.source_screening is not None
        and authorization.case.source_screening.consent_status == ScreeningRecord.ConsentStatus.DECLINED
    ):
        raise PermissionDenied("Akses pendampingan dihentikan karena persetujuan skrining telah ditolak (DECLINED).")
    if actor.role == User.Role.GURU:
        from apps.schools.selectors import authorized_school_ids

        if (
            actor.assigned_school_id != authorization.school_id
            and authorization.school_id not in authorized_school_ids(actor)
        ):
            raise PermissionDenied("Guru hanya dapat merujuk kembali kasus dari sekolahnya sendiri.")
        if authorization.assigned_school_counselor_id != actor.id:
            raise PermissionDenied(
                "Akses ditolak: hanya Guru BK yang secara eksplisit ditugaskan Puskesmas yang dapat menindaklanjuti otorisasi ini."
            )
    if not (reason or "").strip():
        raise ValidationError("Alasan rujukan kembali ke Puskesmas wajib diisi.")

    _assert_case_not_archived(authorization.case)
    authorization.status = SchoolSupportAuthorization.Status.RETURNED_TO_PUSKESMAS
    authorization.return_referral_reason = reason.strip()
    authorization.return_referral_date = timezone.localdate()
    authorization.save(
        update_fields=["status", "return_referral_reason", "return_referral_date", "updated_at"]
    )
    record_audit(
        actor=actor,
        action="case.school_support_returned_to_puskesmas",
        object_type="SchoolSupportAuthorization",
        object_id=authorization.id,
        summary=f"Rujukan kembali ke Puskesmas untuk {authorization.case.case_code}",
    )
    return authorization
