"""Services for participant creation, safe duplicate detection (never auto-merge by name alone), and search."""
from django.db import transaction
from django.db.models import Q, QuerySet
from apps.lifecycle.services import record_audit
from apps.participants.models import Enrollment, Participant
from apps.participants.normalizers import normalize_name
from apps.participants.security import hash_nik
from apps.schools.models import School


def find_duplicate_match(*, full_name: str, nik_plain: str | None = None, nisn: str | None = None, dob=None, school: School | None = None):
    """
    Distinguish exact verified identity match vs possible duplicate requiring human review.
    Returns (match_type, participant_or_None):
      - ('EXACT_NIK', participant) -> safe verified match
      - ('CANDIDATE_REVIEW', participant) -> needs human review (never auto-merge solely by name)
      - ('NONE', None) -> new participant
    """
    if nik_plain:
        nh = hash_nik(nik_plain)
        existing = Participant.objects.filter(nik_hash=nh).first()
        if existing:
            return "EXACT_NIK", existing

    if nisn:
        existing = Participant.objects.filter(nisn=nisn.strip()).first()
        if existing:
            return "CANDIDATE_REVIEW", existing

    norm = normalize_name(full_name)
    if norm:
        qs = Participant.objects.filter(normalized_name=norm)
        if dob is not None:
            cand = qs.filter(dob=dob).first()
            if cand:
                return "CANDIDATE_REVIEW", cand
        if school is not None:
            cand = qs.filter(enrollments__school=school).first()
            if cand:
                return "CANDIDATE_REVIEW", cand
        cand = qs.first()
        if cand:
            return "CANDIDATE_REVIEW", cand

    return "NONE", None


@transaction.atomic
def create_participant_with_enrollment(
    *,
    actor,
    full_name: str,
    school: School,
    grade: int | None = None,
    nik_plain: str | None = None,
    nisn: str | None = None,
    dob=None,
    sex: str | None = None,
    address_text: str = "",
    kelurahan: str = "",
    kecamatan: str = "",
    phone: str = "",
    school_year: str = "2026/2027",
    source_batch_code: str = "",
) -> Participant:
    participant = Participant(
        full_name=full_name.strip(),
        nisn=(nisn or "").strip() or None,
        dob=dob,
        sex=sex or None,
        address_text=(address_text or "").strip(),
        kelurahan=(kelurahan or "").strip(),
        kecamatan=(kecamatan or "").strip(),
        phone=(phone or "").strip(),
        source_batch_code=source_batch_code,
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


def search_participants(*, query: str = "", school_id: str = "", grade: str = "") -> QuerySet[Participant]:
    qs = Participant.objects.prefetch_related("enrollments__school").all()
    q = (query or "").strip()
    if q:
        norm_q = normalize_name(q)
        cond = Q(sijara_id__icontains=q) | Q(normalized_name__icontains=norm_q) | Q(nisn__icontains=q)
        if q.isdigit() and len(q) == 16:
            cond |= Q(nik_hash=hash_nik(q))
        qs = qs.filter(cond)
    if school_id:
        qs = qs.filter(enrollments__school_id=school_id, enrollments__is_current=True)
    if grade and grade.isdigit():
        qs = qs.filter(enrollments__grade=int(grade), enrollments__is_current=True)
    return qs.distinct()
