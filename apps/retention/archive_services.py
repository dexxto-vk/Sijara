"""Encrypted unresolved-case archiving, read-only inspection, key rotation, and controlled restoration."""
import io
import json
import zipfile
from pathlib import Path

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.services import record_audit
from apps.cases.models import FollowUpCase
from apps.notifications.models import Notification
from apps.notifications.services import notify_role
from apps.retention.crypto import (
    decrypt_archive_bytes,
    encrypt_archive_bytes,
    rotate_archive_envelope,
    sha256_hex,
)
from apps.retention.models import ArchiveRecord, LifecycleEvent, LifecycleState, RetentionBatch


def _build_case_archive_zip(case: FollowUpCase) -> tuple[bytes, str, dict]:
    """Bundle full case context into a ZIP archive + non-sensitive outer manifest (zero plaintext NIK/clinical notes)."""
    enr_history = [
        {
            "school_id": str(e.school_id),
            "school_name": e.school.name,
            "grade": e.grade,
            "school_year": e.school_year,
            "status": e.status,
            "is_current": e.is_current,
        }
        for e in case.participant.enrollments.select_related("school").all()
    ]
    scr_data = None
    if case.source_screening:
        scr = case.source_screening
        scr_data = {
            "screening_id": str(scr.id),
            "screening_code": scr.screening_code,
            "screening_date": scr.screening_date.isoformat() if scr.screening_date else None,
            "instrument_code": scr.instrument_code,
            "instrument_version": scr.instrument_version,
            "raw_responses": scr.raw_responses,
            "consent_status": scr.consent_status,
        }

    bundle = {
        "schema_version": "1.0",
        "case": {
            "case_id": str(case.id),
            "case_code": case.case_code,
            "status": case.status,
            "priority": case.priority,
            "case_category": case.case_category,
            "case_created_date": case.case_created_date.isoformat(),
            "source_algorithm_version_label": case.source_algorithm_version_label,
            "source_anxiety_category": case.source_anxiety_category,
            "source_depression_category": case.source_depression_category,
            "source_q7_q11_snapshot": case.source_q7_q11_snapshot,
            "safety_assessment_flag": case.safety_assessment_flag,
            "initial_notes": case.initial_notes,
            "episode_number": case.episode_number,
        },
        "participant": {
            "participant_id": str(case.participant_id),
            "sijara_id": case.participant.sijara_id,
            "full_name": case.participant.full_name,
            "enrollments": enr_history,
        },
        "school": {"school_id": str(case.school_id), "name": case.school.name},
        "source_screening": scr_data,
        "risk_indicators": [
            {"question_code": ri.question_code, "risk_category": ri.risk_category, "priority_status": ri.priority_status}
            for ri in case.linked_risk_indicators.all()
        ],
        "status_history": [
            {
                "previous_status": tr.previous_status,
                "new_status": tr.new_status,
                "reason": tr.reason,
                "is_reopen": tr.is_reopen,
                "created_at": tr.created_at.isoformat(),
            }
            for tr in case.status_transitions.all()
        ],
        "assignment_history": [
            {
                "new_staff_id": str(a.new_staff_id) if a.new_staff_id else None,
                "notes": a.notes,
                "created_at": a.created_at.isoformat(),
            }
            for a in case.assignment_history.all()
        ],
        "follow_ups": [
            {
                "follow_up_code": fu.follow_up_code,
                "activity_date": fu.activity_date.isoformat(),
                "activity_type": fu.activity_type,
                "description": fu.description,
                "outcome": fu.outcome,
            }
            for fu in case.follow_ups.all()
        ],
        "referrals": [
            {
                "referral_code": rf.referral_code,
                "destination_facility": rf.destination_facility,
                "referral_date": rf.referral_date.isoformat(),
                "status": rf.status,
                "follow_up_result": rf.follow_up_result,
            }
            for rf in case.referrals.all()
        ],
        "attachments": [],
    }

    zbuf = io.BytesIO()
    att_checksums = {}
    root = Path(settings.PRIVATE_STORAGE_ROOT)
    with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as zf:
        for doc in case.documents.all():
            att_entry = {
                "document_code": doc.document_code,
                "original_filename": doc.original_filename,
                "mime_type": doc.mime_type,
                "visibility": doc.visibility,
                "sha256_hash": doc.sha256_hash,
            }
            bundle["attachments"].append(att_entry)
            src_file = root / doc.stored_relative_path
            if src_file.exists():
                b = src_file.read_bytes()
                att_checksums[doc.document_code] = sha256_hex(b)
                zf.writestr(f"attachments/{doc.document_code}_{doc.original_filename}", b)

        bundle_bytes = json.dumps(bundle, ensure_ascii=False, indent=2).encode("utf-8")
        inner_manifest = {
            "schema_version": "1.0",
            "case_code": case.case_code,
            "bundle_sha256": sha256_hex(bundle_bytes),
            "attachment_checksums": att_checksums,
            "created_at": timezone.now().isoformat(),
        }
        zf.writestr("case_bundle.json", bundle_bytes)
        zf.writestr("inner_manifest.json", json.dumps(inner_manifest, indent=2).encode("utf-8"))

    zip_bytes = zbuf.getvalue()
    plain_sha = sha256_hex(zip_bytes)

    # Non-sensitive manifest stored in DB (ZERO plaintext NIK, ZERO clinical narratives!)
    non_sensitive_manifest = {
        "schema_version": "1.0",
        "original_case_code": case.case_code,
        "original_screening_code": case.source_screening.screening_code if case.source_screening else "",
        "original_participant_sijara_id": case.participant.sijara_id,
        "school_name": case.school.name,
        "algorithm_version": case.source_algorithm_version_label,
        "follow_up_count": len(bundle["follow_ups"]),
        "referral_count": len(bundle["referrals"]),
        "attachment_count": len(bundle["attachments"]),
        "plaintext_package_sha256": plain_sha,
    }
    return zip_bytes, plain_sha, non_sensitive_manifest


@transaction.atomic
def archive_unresolved_case(
    *,
    actor: User,
    case: FollowUpCase,
    batch: RetentionBatch | None = None,
) -> ArchiveRecord:
    """Idempotently archive an unresolved expired case into AES-256-GCM encrypted private storage without closing it."""
    if not actor or not actor.is_puskesmas_staff:
        raise PermissionDenied("Hanya staf Puskesmas berwenang yang dapat mengarsipkan kasus.")

    existing = ArchiveRecord.objects.filter(original_case_id=str(case.id), is_restored=False).first()
    if existing:
        return existing

    zip_bytes, _, non_sensitive_manifest = _build_case_archive_zip(case)
    envelope, key_id, enc_sha = encrypt_archive_bytes(zip_bytes)

    auth_date = case.source_screening.screening_date if case.source_screening else case.case_created_date
    cal_year = auth_date.year if auth_date else timezone.localdate().year

    arc = ArchiveRecord(
        batch=batch,
        archive_type=ArchiveRecord.ArchiveType.UNRESOLVED_CASE,
        original_case_id=str(case.id),
        original_case_code=case.case_code,
        original_screening_id=str(case.source_screening_id) if case.source_screening_id else "",
        original_screening_code=case.source_screening.screening_code if case.source_screening else "",
        original_participant_id=str(case.participant_id),
        original_participant_sijara_id=case.participant.sijara_id,
        school=case.school,
        calendar_year=cal_year,
        period_label=case.reporting_period.label,
        instrument_code=case.source_screening.instrument_code if case.source_screening else "MMYS_10_18",
        algorithm_version_label=case.source_algorithm_version_label,
        original_case_status=case.status,
        stored_relative_path="pending",
        encrypted_sha256=enc_sha,
        encryption_key_id=key_id,
        non_sensitive_manifest=non_sensitive_manifest,
        created_by=actor,
    )
    arc.save()

    rel_path = Path("archives") / f"{arc.archive_code}.sijara.enc"
    abs_path = Path(settings.PRIVATE_STORAGE_ROOT) / rel_path
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_bytes(envelope)
    arc.stored_relative_path = rel_path.as_posix()
    arc.save(update_fields=["stored_relative_path"])

    # Mark case as archived (read-only) WITHOUT closing it
    case.is_archived = True
    case.archived_at = timezone.now()
    case.save(update_fields=["is_archived", "archived_at", "updated_at"])

    LifecycleEvent.objects.create(
        batch=batch,
        event_type="archive.case_archived",
        object_type="ArchiveRecord",
        object_id=str(arc.id),
        previous_state=LifecycleState.ARCHIVE_REQUIRED,
        new_state=LifecycleState.ARCHIVED,
        summary=f"Mengarsipkan kasus belum selesai {case.case_code} -> {arc.archive_code} (AES-256-GCM {key_id})",
        actor=actor,
    )
    record_audit(
        actor=actor,
        action="retention.case_archived",
        object_type="ArchiveRecord",
        object_id=arc.id,
        summary=f"Arsip terenkripsi {arc.archive_code} dibuat untuk kasus {case.case_code}",
    )
    return arc


def verify_and_read_archive(*, user: User, archive_record: ArchiveRecord) -> tuple[bytes, dict]:
    """Verify outer SHA-256, AES-GCM tag, and inner plaintext SHA-256 before returning decrypted bundle."""
    if not user or not user.is_puskesmas_staff:
        raise PermissionDenied("Guru atau pengguna tidak berwenang dilarang mengakses arsip klinis.")

    abs_path = Path(settings.PRIVATE_STORAGE_ROOT) / archive_record.stored_relative_path
    if not abs_path.exists():
        raise ValidationError("Berkas arsip terenkripsi tidak ditemukan di penyimpanan privat.")

    envelope = abs_path.read_bytes()
    zip_bytes, _ = decrypt_archive_bytes(envelope, expected_encrypted_sha256=archive_record.encrypted_sha256)

    expected_plain = archive_record.non_sensitive_manifest.get("plaintext_package_sha256", "")
    if expected_plain and sha256_hex(zip_bytes) != expected_plain:
        raise ValidationError("Checksum SHA-256 paket arsip bagian dalam tidak cocok.")

    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        inner_manifest = json.loads(zf.read("inner_manifest.json").decode("utf-8"))
        bundle_bytes = zf.read("case_bundle.json")
        if sha256_hex(bundle_bytes) != inner_manifest.get("bundle_sha256"):
            raise ValidationError("Checksum SHA-256 isi bundle kasus rusak.")
        bundle = json.loads(bundle_bytes.decode("utf-8"))

    return zip_bytes, bundle


@transaction.atomic
def rotate_archive_record_key(*, admin_user: User, archive_record: ArchiveRecord) -> ArchiveRecord:
    if not admin_user or not admin_user.is_admin_role:
        raise PermissionDenied("Hanya Administrator yang berwenang melakukan rotasi kunci enkripsi arsip.")

    abs_path = Path(settings.PRIVATE_STORAGE_ROOT) / archive_record.stored_relative_path
    if not abs_path.exists():
        raise ValidationError("Berkas arsip tidak ditemukan untuk rotasi kunci.")

    old_env = abs_path.read_bytes()
    new_env, new_key_id, new_enc_sha = rotate_archive_envelope(
        old_env, expected_encrypted_sha256=archive_record.encrypted_sha256
    )
    abs_path.write_bytes(new_env)

    old_kid = archive_record.encryption_key_id
    archive_record.encryption_key_id = new_key_id
    archive_record.encrypted_sha256 = new_enc_sha
    archive_record.save(update_fields=["encryption_key_id", "encrypted_sha256"])

    LifecycleEvent.objects.create(
        event_type="archive.key_rotated",
        object_type="ArchiveRecord",
        object_id=str(archive_record.id),
        summary=f"Rotasi kunci arsip {archive_record.archive_code}: {old_kid} -> {new_key_id}",
        actor=admin_user,
    )
    return archive_record


@transaction.atomic
def restore_archived_case(*, actor: User, archive_record: ArchiveRecord, reason: str) -> FollowUpCase:
    """
    Controlled archive restoration (ADMIN and PJ_KESWA only).
    Preserves original Case ID, Screening ID, algorithm version, and audit history; prevents duplicate restoration.
    """
    if not actor or not getattr(actor, "is_authenticated", False) or actor.role not in {User.Role.ADMIN, User.Role.PJ_KESWA}:
        raise PermissionDenied("Hanya Administrator dan PJ Kesehatan Jiwa yang berwenang merestorasi arsip klinis.")
    if not (reason or "").strip():
        raise ValidationError("Alasan tertulis wajib diisi untuk restorasi arsip.")
    if archive_record.is_restored:
        raise ValidationError(f"Arsip {archive_record.archive_code} sudah pernah direstorasi (pencegahan duplikasi).")

    # Verify full encryption & SHA-256 integrity before restoring
    verify_and_read_archive(user=actor, archive_record=archive_record)

    case = FollowUpCase.objects.filter(id=archive_record.original_case_id).first()
    if case is None:
        raise ValidationError("Kasus asli tidak ditemukan pada database terpusat.")
    if not case.is_archived:
        raise ValidationError(f"Kasus {case.case_code} sudah berada dalam status aktif (mencegah duplikasi).")

    case.is_archived = False
    case.updated_by = actor
    case.save(update_fields=["is_archived", "updated_by", "updated_at"])

    archive_record.is_restored = True
    archive_record.restored_at = timezone.now()
    archive_record.restored_by = actor
    archive_record.restoration_reason = reason.strip()
    archive_record.save(update_fields=["is_restored", "restored_at", "restored_by", "restoration_reason"])

    LifecycleEvent.objects.create(
        batch=archive_record.batch,
        event_type="archive.case_restored",
        object_type="FollowUpCase",
        object_id=str(case.id),
        previous_state=LifecycleState.ARCHIVED,
        new_state=LifecycleState.ACTIVE,
        summary=f"Restorasi arsip {archive_record.archive_code} -> kasus asli {case.case_code}",
        actor=actor,
    )
    record_audit(
        actor=actor,
        action="retention.archive_restored",
        object_type="ArchiveRecord",
        object_id=archive_record.id,
        summary=f"Merestorasi arsip {archive_record.archive_code} (kasus asli {case.case_code}): {reason.strip()[:120]}",
    )
    notify_role(
        role=User.Role.PJ_KESWA,
        category=Notification.Category.CASE_REOPENED,
        title=f"Arsip Kasus {case.case_code} Direstorasi",
        message=f"Arsip {archive_record.archive_code} telah direstorasi oleh {actor.full_name}.",
        related_case_code=case.case_code,
        action_url=f"/kasus/{case.id}/",
        exclude_user=actor,
    )
    return case
