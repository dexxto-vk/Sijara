"""Services for participant identity, 4-tier duplicate matching, profile change tracking, school transfers, screening encounters, and PostgreSQL pg_trgm search."""
import datetime

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from apps.audit.services import record_audit
from apps.participants.models import (
    Enrollment,
    Participant,
    ParticipantChangeLog,
    ReportingPeriod,
    ScreeningRecord,
)
from apps.participants.normalizers import compute_age_and_bnba_range, normalize_name
from apps.participants.security import all_nik_hashes
from apps.schools.models import School
from apps.schools.selectors import authorized_school_ids


def find_duplicate_match(
    *,
    sijara_id: str | None = None,
    full_name: str = "",
    nik_plain: str | None = None,
    nisn: str | None = None,
    dob: datetime.date | None = None,
    school: School | None = None,
):
    """
    4-tier participant matching classification:
      1. EXACT_MATCH (SIJARA ID or verified NIK hash)
      2. HIGH_CONFIDENCE_POSSIBLE (NISN or normalized_name + DOB)
      3. UNCERTAIN (normalized_name + school or normalized_name alone) -> never auto-merge
      4. NEW (no match)
    """
    if sijara_id:
        existing = Participant.objects.filter(sijara_id__iexact=sijara_id.strip()).first()
        if existing:
            return "EXACT_MATCH", existing

    if nik_plain:
        existing = Participant.objects.filter(nik_hash__in=all_nik_hashes(nik_plain)).first()
        if existing:
            return "EXACT_MATCH", existing

    norm = normalize_name(full_name)
    if nisn:
        existing = Participant.objects.filter(nisn=nisn.strip()).first()
        if existing:
            return "HIGH_CONFIDENCE_POSSIBLE", existing

    if norm and dob is not None:
        cand = Participant.objects.filter(normalized_name=norm, dob=dob).first()
        if cand:
            return "HIGH_CONFIDENCE_POSSIBLE", cand

    if norm:
        if school is not None:
            cand = Participant.objects.filter(normalized_name=norm, enrollments__school=school).first()
            if cand:
                return "UNCERTAIN", cand
        cand = Participant.objects.filter(normalized_name=norm).first()
        if cand:
            return "UNCERTAIN", cand

    return "NEW", None


@transaction.atomic
def create_participant_with_enrollment(
    *,
    actor,
    full_name: str,
    school: School,
    grade: int | None = None,
    nik_plain: str | None = None,
    nisn: str | None = None,
    dob: datetime.date | None = None,
    age_years: int | None = None,
    sex: str | None = None,
    address_text: str = "",
    kelurahan: str = "",
    kecamatan: str = "",
    phone: str = "",
    school_year: str = "2026/2027",
    source_type: str = Participant.SourceType.MANUAL,
    source_batch_code: str = "",
) -> Participant:
    participant = Participant(
        full_name=full_name.strip(),
        nisn=(nisn or "").strip() or None,
        dob=dob,
        age_years=age_years,
        sex=sex or None,
        address_text=(address_text or "").strip(),
        kelurahan=(kelurahan or "").strip(),
        kecamatan=(kecamatan or "").strip(),
        phone=(phone or "").strip(),
        source_type=source_type,
        source_batch_code=source_batch_code,
        created_by=actor if getattr(actor, "is_authenticated", False) else None,
    )
    participant.set_nik(nik_plain)
    participant.save()

    Enrollment.objects.create(
        participant=participant,
        school=school,
        grade=grade,
        school_year=school_year,
        is_current=True,
    )

    record_audit(
        actor=actor,
        action="participant.created",
        object_type="Participant",
        object_id=participant.id,
        summary=f"Menambahkan peserta {participant.sijara_id} ({school.name}, Kelas {grade or '-'})",
    )
    return participant


@transaction.atomic
def update_participant_profile(
    *,
    actor,
    participant: Participant,
    full_name: str,
    nik_plain: str | None = None,
    nisn: str | None = None,
    dob: datetime.date | None = None,
    age_years: int | None = None,
    sex: str | None = None,
    address_text: str = "",
    kelurahan: str = "",
    kecamatan: str = "",
    phone: str = "",
) -> Participant:
    """Update participant details while preserving field-level change logs (never logging raw NIK)."""
    changes = []

    def track(field, old_v, new_v):
        if (old_v or "") != (new_v or ""):
            changes.append((field, str(old_v or ""), str(new_v or "")))

    track("full_name", participant.full_name, full_name.strip())
    participant.full_name = full_name.strip()

    new_nisn = (nisn or "").strip() or None
    track("nisn", participant.nisn, new_nisn)
    participant.nisn = new_nisn

    track("dob", participant.dob.strftime("%d/%m/%Y") if participant.dob else "", dob.strftime("%d/%m/%Y") if dob else "")
    participant.dob = dob

    track("age_years", participant.age_years, age_years)
    participant.age_years = age_years

    track("sex", participant.sex, sex or None)
    participant.sex = sex or None

    track("address_text", participant.address_text, (address_text or "").strip())
    participant.address_text = (address_text or "").strip()

    track("kelurahan", participant.kelurahan, (kelurahan or "").strip())
    participant.kelurahan = (kelurahan or "").strip()

    track("kecamatan", participant.kecamatan, (kecamatan or "").strip())
    participant.kecamatan = (kecamatan or "").strip()

    track("phone", participant.phone, (phone or "").strip())
    participant.phone = (phone or "").strip()

    if nik_plain:
        old_status = participant.nik_status
        participant.set_nik(nik_plain)
        track("nik_status", old_status, participant.nik_status)

    participant.save()

    safe_actor = actor if getattr(actor, "is_authenticated", False) else None
    for field, old_v, new_v in changes:
        ParticipantChangeLog.objects.create(
            participant=participant,
            changed_by=safe_actor,
            field_name=field,
            old_value=old_v,
            new_value=new_v,
        )

    if changes:
        record_audit(
            actor=actor,
            action="participant.updated",
            object_type="Participant",
            object_id=participant.id,
            summary=f"Memperbarui profil {participant.sijara_id} ({len(changes)} kolom)",
        )
    return participant


@transaction.atomic
def transfer_participant_school(
    *,
    actor,
    participant: Participant,
    new_school: School,
    grade: int | None,
    school_year: str = "2026/2027",
    effective_date: datetime.date | None = None,
) -> Enrollment:
    """Close current enrollment as TRANSFERRED and create a new active Enrollment without overwriting history."""
    participant = Participant.objects.select_for_update().get(pk=participant.pk)
    eff = effective_date or timezone.localdate()
    participant.enrollments.filter(is_current=True).update(
        is_current=False,
        valid_to=eff,
        status=Enrollment.Status.TRANSFERRED,
    )
    enr = Enrollment.objects.create(
        participant=participant,
        school=new_school,
        grade=grade,
        school_year=school_year,
        valid_from=eff,
        status=Enrollment.Status.ACTIVE,
        is_current=True,
    )
    record_audit(
        actor=actor,
        action="participant.school_transferred",
        object_type="Participant",
        object_id=participant.id,
        summary=f"Riwayat pindah sekolah {participant.sijara_id} -> {new_school.name} (Kelas {grade or '-'})",
    )
    return enr


@transaction.atomic
def record_screening_encounter(
    *,
    actor,
    participant: Participant,
    school: School,
    period: ReportingPeriod,
    screening_date: datetime.date,
    instrument_code: str = "MMYS_10_18",
    instrument_version: str = "v1.0",
    raw_responses: dict | None = None,
    consent_status: str = ScreeningRecord.ConsentStatus.UNKNOWN,
    consent_source: str = "",
    consent_timestamp=None,
    respondent_type: str | None = None,
    respondent_relationship: str = "",
    screening_purpose: str = ScreeningRecord.ScreeningPurpose.ANNUAL_ROUTINE,
    rescreening_reason: str = "",
    supplemental_indicators_approved: bool = False,
    source: str = ScreeningRecord.Source.MANUAL,
    import_batch_code: str = "",
) -> ScreeningRecord:
    """
    Create a new historical ScreeningRecord without ever overwriting previous encounters or assuming consent:
      - Rejects invalid consent_status values (fail-closed).
      - DECLINED: strips clinical raw_responses to {}, never scores, never creates risk indicators.
      - UNKNOWN / PENDING: holds automatic clinical scoring (verification_status=NEEDS_REVIEW).
      - OBTAINED: enforces clinical age & respondent-mechanism eligibility (7-9 proxy vs 10-18 self)
        & authorized active algorithm before scoring.
    """
    if consent_status not in ScreeningRecord.ConsentStatus.values:
        raise ValidationError(f"Status persetujuan tidak valid: '{consent_status}'.")
    if screening_purpose not in ScreeningRecord.ScreeningPurpose.values:
        raise ValidationError(f"Tujuan skrining tidak valid: '{screening_purpose}'.")

    is_declined = consent_status == ScreeningRecord.ConsentStatus.DECLINED
    effective_raw_responses = {} if is_declined else (raw_responses or {})

    age_info = compute_age_and_bnba_range(participant.dob, screening_date, school, participant.age_years)
    if respondent_type is None:
        resolved_age = age_info.get("age")
        if resolved_age is not None and 7 <= resolved_age <= 9:
            eff_respondent_type = ScreeningRecord.RespondentType.UNSPECIFIED
        else:
            eff_respondent_type = ScreeningRecord.RespondentType.SELF
    else:
        if respondent_type not in ScreeningRecord.RespondentType.values:
            raise ValidationError(f"Jenis responden tidak valid: '{respondent_type}'.")
        eff_respondent_type = respondent_type

    safe_actor = actor if getattr(actor, "is_authenticated", False) else None
    ts = consent_timestamp or (
        timezone.now()
        if consent_status in {ScreeningRecord.ConsentStatus.OBTAINED, ScreeningRecord.ConsentStatus.DECLINED}
        else None
    )
    initial_verification = (
        ScreeningRecord.VerificationStatus.VERIFIED
        if is_declined
        else (
            ScreeningRecord.VerificationStatus.NEEDS_REVIEW
            if consent_status != ScreeningRecord.ConsentStatus.OBTAINED
            else ScreeningRecord.VerificationStatus.PENDING
        )
    )
    rec = ScreeningRecord.objects.create(
        participant=participant,
        school=school,
        period=period,
        screening_date=screening_date,
        instrument_code=instrument_code,
        instrument_version=instrument_version,
        raw_responses=effective_raw_responses,
        consent_status=consent_status,
        consent_source=(consent_source or "").strip()[:120],
        consent_timestamp=ts,
        consent_recorded_by=safe_actor if consent_status != ScreeningRecord.ConsentStatus.UNKNOWN else None,
        respondent_type=eff_respondent_type,
        respondent_relationship=(respondent_relationship or "").strip()[:64],
        screening_purpose=screening_purpose,
        rescreening_reason=(rescreening_reason or "").strip()[:255],
        supplemental_indicators_approved=bool(supplemental_indicators_approved),
        bnba_age_range=age_info["bnba_age_range"],
        age_estimated=age_info["age_estimated"],
        source=source,
        import_batch_code=import_batch_code,
        verification_status=initial_verification,
        created_by=safe_actor,
    )
    record_audit(
        actor=actor,
        action="screening.recorded",
        object_type="ScreeningRecord",
        object_id=rec.id,
        summary=f"Mencatat skrining {rec.screening_code} untuk {participant.sijara_id} ({instrument_code}, consent={consent_status})",
    )
    if rec.raw_responses and rec.consent_status == ScreeningRecord.ConsentStatus.OBTAINED:
        from apps.screening.services import score_screening_record

        score_screening_record(screening=rec, actor=actor, execution_source=source)
        rec.refresh_from_db()
    return rec


def search_participants(
    *,
    user=None,
    query: str = "",
    school_id: str = "",
    grade: str = "",
    kelurahan: str = "",
    kecamatan: str = "",
    age: str = "",
) -> QuerySet[Participant]:
    qs = Participant.objects.prefetch_related("enrollments__school").all()
    if user is not None and not user.is_puskesmas_staff:
        allowed = authorized_school_ids(user)
        qs = qs.filter(enrollments__school_id__in=allowed, enrollments__is_current=True)

    q = (query or "").strip()
    if q:
        norm_q = normalize_name(q)
        cond = Q(sijara_id__icontains=q) | Q(normalized_name__icontains=norm_q) | Q(nisn__icontains=q)
        if q.isdigit() and len(q) == 16 and (user is None or user.is_puskesmas_staff):
            cond |= Q(nik_hash__in=all_nik_hashes(q))
        if connection.vendor == "postgresql" and len(norm_q) >= 3:
            from django.contrib.postgres.search import TrigramSimilarity
            qs = qs.annotate(name_sim=TrigramSimilarity("normalized_name", norm_q)).filter(
                cond | Q(name_sim__gt=0.25)
            ).order_by("-name_sim", "-created_at")
        else:
            qs = qs.filter(cond)
    if school_id:
        qs = qs.filter(enrollments__school_id=school_id, enrollments__is_current=True)
    if grade and str(grade).isdigit():
        qs = qs.filter(enrollments__grade=int(grade), enrollments__is_current=True)
    if kelurahan:
        qs = qs.filter(kelurahan__icontains=kelurahan.strip())
    if kecamatan:
        qs = qs.filter(kecamatan__icontains=kecamatan.strip())
    if age and str(age).isdigit():
        qs = qs.filter(age_years=int(age))
    return qs.distinct()


def search_screenings(
    *,
    user,
    query: str = "",
    school_id: str = "",
    grade: str = "",
    period_id: str = "",
    instrument_code: str = "",
    source: str = "",
    verification_status: str = "",
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
) -> QuerySet[ScreeningRecord]:
    qs = ScreeningRecord.objects.select_related("participant", "school", "period").prefetch_related("participant__enrollments")
    if not user.is_puskesmas_staff:
        qs = qs.filter(school_id__in=authorized_school_ids(user))

    q = (query or "").strip()
    if q:
        norm_q = normalize_name(q)
        cond = Q(screening_code__icontains=q) | Q(participant__sijara_id__icontains=q) | Q(participant__normalized_name__icontains=norm_q)
        if user.is_puskesmas_staff:
            cond |= Q(participant__nisn__icontains=q)
            if q.isdigit() and len(q) == 16:
                cond |= Q(participant__nik_hash__in=all_nik_hashes(q))
        qs = qs.filter(cond)
    if school_id:
        qs = qs.filter(school_id=school_id)
    if grade and str(grade).isdigit():
        qs = qs.filter(participant__enrollments__grade=int(grade), participant__enrollments__is_current=True)
    if period_id:
        qs = qs.filter(period_id=period_id)
    if instrument_code:
        qs = qs.filter(instrument_code=instrument_code)
    if source:
        qs = qs.filter(source=source)
    if verification_status:
        qs = qs.filter(verification_status=verification_status)
    if date_from:
        qs = qs.filter(screening_date__gte=date_from)
    if date_to:
        qs = qs.filter(screening_date__lte=date_to)
    return qs.distinct()
