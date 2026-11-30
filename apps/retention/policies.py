"""Retention policy configuration, date classification, and dependency-aware eligibility engine."""
import datetime

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.analytics.models import ReportRun
from apps.audit.services import record_audit
from apps.cases.models import FollowUpCase
from apps.participants.models import ScreeningRecord
from apps.retention.models import LegalHold, LifecycleEvent, LifecycleState, RetentionPolicy

UNRESOLVED_CASE_STATUSES = {
    FollowUpCase.Status.NEW,
    FollowUpCase.Status.PENDING_REVIEW,
    FollowUpCase.Status.UNDER_ASSESSMENT,
    FollowUpCase.Status.FOLLOW_UP_IN_PROGRESS,
    FollowUpCase.Status.WAITING_FOR_FAMILY,
    FollowUpCase.Status.REFERRED,
    FollowUpCase.Status.WAITING_FOR_REFERRAL_RESULT,
}


def get_active_retention_policy() -> RetentionPolicy:
    policy = RetentionPolicy.objects.filter(is_active=True).first()
    if policy is None:
        policy = RetentionPolicy.objects.create(
            operational_years_retained=2,
            production_purge_approved=False,
            sensitive_report_retention_days=7,
            nonsensitive_report_retention_days=90,
            backup_retention_days=30,
        )
    return policy


@transaction.atomic
def update_retention_policy(
    *,
    admin_user: User,
    operational_years_retained: int | None = None,
    sensitive_report_retention_days: int | None = None,
    nonsensitive_report_retention_days: int | None = None,
    backup_retention_days: int | None = None,
    production_purge_approved: bool | None = None,
    approval_note: str = "",
) -> RetentionPolicy:
    if not admin_user or not admin_user.is_admin_role:
        raise PermissionDenied("Hanya Administrator yang berwenang mengubah kebijakan retensi data.")

    policy = get_active_retention_policy()
    if operational_years_retained is not None:
        if operational_years_retained < 2 or operational_years_retained > 10:
            raise ValidationError("Jendela retensi operasional minimal 2 tahun kalender (tahun berjalan + 1 tahun sebelumnya).")
        policy.operational_years_retained = operational_years_retained
    if sensitive_report_retention_days is not None:
        if sensitive_report_retention_days < 1 or sensitive_report_retention_days > 30:
            raise ValidationError("Retensi file laporan sensitif harus antara 1 sampai 30 hari.")
        policy.sensitive_report_retention_days = sensitive_report_retention_days
    if nonsensitive_report_retention_days is not None:
        if nonsensitive_report_retention_days < 7 or nonsensitive_report_retention_days > 365:
            raise ValidationError("Retensi file laporan non-sensitif harus antara 7 sampai 365 hari.")
        policy.nonsensitive_report_retention_days = nonsensitive_report_retention_days
    if backup_retention_days is not None:
        policy.backup_retention_days = max(7, min(365, backup_retention_days))

    if production_purge_approved is not None:
        if production_purge_approved and not (approval_note or "").strip():
            raise ValidationError("Catatan persetujuan formal wajib diisi untuk mengaktifkan penghapusan produksi.")
        policy.production_purge_approved = production_purge_approved
        if production_purge_approved:
            policy.production_purge_approved_by = admin_user
            policy.production_purge_approved_at = timezone.now()
            policy.production_purge_approval_note = approval_note.strip()

    policy.updated_by = admin_user
    policy.save()

    LifecycleEvent.objects.create(
        event_type="policy.updated",
        object_type="RetentionPolicy",
        object_id=str(policy.id),
        summary=(
            f"Memperbarui kebijakan retensi: {policy.operational_years_retained} th, "
            f"laporan sensitif {policy.sensitive_report_retention_days}h / non-sensitif {policy.nonsensitive_report_retention_days}h, "
            f"purge produksi={'DISETUJUI' if policy.production_purge_approved else 'TERKUNCI'}"
        ),
        actor=admin_user,
    )
    record_audit(
        actor=admin_user,
        action="retention.policy_updated",
        object_type="RetentionPolicy",
        object_id=policy.id,
        summary="Memperbarui konfigurasi kebijakan retensi data SIJARA",
    )
    return policy


def classify_record_date(
    record_date: datetime.date | None,
    *,
    reference_year: int,
    operational_years_retained: int = 2,
) -> str:
    """
    Classify an authoritative event date against the calendar-year retention window.
    - Current year & immediately preceding year (e.g. 2026 & 2025 when ref=2026) -> ACTIVE
    - Older than window (e.g. <= 2024) -> EXPIRED
    - Missing or implausible date (< 1990 or > reference_year + 1) -> REVIEW_REQUIRED (never silently expired!)
    """
    if record_date is None or not isinstance(record_date, datetime.date):
        return LifecycleState.REVIEW_REQUIRED
    if record_date.year < 1990 or record_date.year > reference_year + 1:
        return LifecycleState.REVIEW_REQUIRED
    cutoff_year = reference_year - operational_years_retained
    if record_date.year <= cutoff_year:
        return "EXPIRED"
    return LifecycleState.ACTIVE


def get_active_legal_holds() -> dict[str, set[str]]:
    holds: dict[str, set[str]] = {
        LegalHold.TargetType.PARTICIPANT: set(),
        LegalHold.TargetType.CASE: set(),
        LegalHold.TargetType.SCREENING: set(),
        LegalHold.TargetType.SCHOOL: set(),
    }
    for h in LegalHold.objects.filter(is_active=True).only("target_type", "target_id"):
        holds[h.target_type].add(str(h.target_id))
    return holds


@transaction.atomic
def place_legal_hold(*, admin_user: User, target_type: str, target_id: str, reason: str) -> LegalHold:
    if not admin_user or not admin_user.is_admin_role:
        raise PermissionDenied("Hanya Administrator yang dapat menetapkan legal/administrative hold.")
    if not (reason or "").strip():
        raise ValidationError("Alasan penetapan hold wajib diisi.")
    hold = LegalHold.objects.create(
        target_type=target_type,
        target_id=str(target_id),
        reason=reason.strip(),
        is_active=True,
        placed_by=admin_user,
    )
    LifecycleEvent.objects.create(
        event_type="legal_hold.placed",
        object_type=target_type,
        object_id=str(target_id),
        summary=f"Menetapkan {hold.hold_code}: {hold.reason[:120]}",
        actor=admin_user,
    )
    return hold


def evaluate_retention_eligibility(
    *,
    reference_year: int | None = None,
    policy: RetentionPolicy | None = None,
    now: datetime.datetime | None = None,
) -> dict:
    """Dependency-aware retention eligibility scan across screenings, cases, participants, and ReportRun files."""
    pol = policy or get_active_retention_policy()
    ref_year = reference_year or timezone.localdate().year
    cutoff_year = ref_year - pol.operational_years_retained
    current_dt = now or timezone.now()
    holds = get_active_legal_holds()

    active_screenings_count = 0
    expired_eligible_screenings = []
    held_screenings = []
    review_required_screenings = []

    # Participants that have at least one ACTIVE-window screening MUST remain in operational DB
    active_window_participant_ids = set(
        ScreeningRecord.objects.filter(screening_date__year__gt=cutoff_year, screening_date__year__lte=ref_year + 1)
        .values_list("participant_id", flat=True)
        .distinct()
    )

    unresolved_case_screening_ids = set(
        FollowUpCase.objects.filter(status__in=UNRESOLVED_CASE_STATUSES, is_archived=False)
        .exclude(source_screening__isnull=True)
        .values_list("source_screening_id", flat=True)
    )

    for scr in ScreeningRecord.objects.select_related("participant", "school", "period").iterator(chunk_size=500):
        cls = classify_record_date(
            scr.screening_date,
            reference_year=ref_year,
            operational_years_retained=pol.operational_years_retained,
        )
        if cls == LifecycleState.ACTIVE:
            active_screenings_count += 1
        elif cls == LifecycleState.REVIEW_REQUIRED:
            review_required_screenings.append(scr)
        else:
            is_held = (
                str(scr.id) in holds[LegalHold.TargetType.SCREENING]
                or str(scr.participant_id) in holds[LegalHold.TargetType.PARTICIPANT]
                or str(scr.school_id) in holds[LegalHold.TargetType.SCHOOL]
            )
            if is_held or scr.id in unresolved_case_screening_ids:
                held_screenings.append(scr)
            else:
                expired_eligible_screenings.append(scr)

    # Unresolved cases whose source screening or creation date falls <= cutoff_year -> MUST be archived, NEVER purged
    unresolved_cases_to_archive = []
    for c in FollowUpCase.objects.filter(status__in=UNRESOLVED_CASE_STATUSES, is_archived=False).select_related(
        "participant", "school", "source_screening", "reporting_period"
    ):
        auth_date = c.source_screening.screening_date if c.source_screening else c.case_created_date
        if classify_record_date(auth_date, reference_year=ref_year, operational_years_retained=pol.operational_years_retained) == "EXPIRED":
            unresolved_cases_to_archive.append(c)

    # ReportRun physical file expiry (strictly calculated from created_at, NEVER reset by downloads)
    sens_cutoff = current_dt - datetime.timedelta(days=pol.sensitive_report_retention_days)
    nonsens_cutoff = current_dt - datetime.timedelta(days=pol.nonsensitive_report_retention_days)
    expired_sensitive_reports = list(
        ReportRun.objects.filter(
            include_sensitive=True,
            created_at__lte=sens_cutoff,
        ).exclude(stored_relative_path="")
    )
    expired_nonsensitive_reports = list(
        ReportRun.objects.filter(
            include_sensitive=False,
            created_at__lte=nonsens_cutoff,
        ).exclude(stored_relative_path="")
    )

    protected_multi_year_participants = {
        s.participant_id for s in expired_eligible_screenings if s.participant_id in active_window_participant_ids
    }

    return {
        "reference_year": ref_year,
        "cutoff_year": cutoff_year,
        "operational_years": [ref_year, ref_year - 1],
        "active_screenings_count": active_screenings_count,
        "expired_eligible_screenings": expired_eligible_screenings,
        "held_screenings": held_screenings,
        "review_required_screenings": review_required_screenings,
        "unresolved_cases_to_archive": unresolved_cases_to_archive,
        "protected_multi_year_participants": protected_multi_year_participants,
        "expired_sensitive_reports": expired_sensitive_reports,
        "expired_nonsensitive_reports": expired_nonsensitive_reports,
    }
