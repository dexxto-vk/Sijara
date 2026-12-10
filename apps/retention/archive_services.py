"""Encrypted unresolved-case archiving, controlled operational removal, read-only inspection, key rotation, and true reconstruction restoration."""
import datetime
import io
import json
import os
import uuid
import zipfile
from pathlib import Path

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.services import AuditLog, record_audit
from apps.cases.models import (
    CaseAssignmentHistory,
    CaseStatusTransition,
    FollowUpCase,
    ReferralRecord,
    SchoolSupportAuthorization,
)
from apps.documentation.models import CaseDocument, FollowUpRecord
from apps.documentation.services import (
    decrypt_document_bytes,
    encrypt_document_bytes,
    is_encrypted_document_bytes,
    verify_stored_case_document,
)
from apps.notifications.models import Notification
from apps.notifications.services import notify_role
from apps.participants.models import Enrollment, Participant, ReportingPeriod, ScreeningRecord
from apps.participants.normalizers import normalize_name
from apps.retention.crypto import (
    decrypt_archive_bytes,
    encrypt_archive_bytes,
    rotate_archive_envelope,
    sha256_hex,
)
from apps.retention.models import ArchiveRecord, LifecycleEvent, LifecycleState, RetentionBatch
from apps.schools.models import School
from apps.screening.models import AlgorithmVersion, RiskIndicator, ScoringExecution, ScreeningResult
from config.version import ARCHIVE_BUNDLE_SCHEMA_VERSION

ARCHIVE_WRITE_ROLES = {User.Role.ADMIN, User.Role.PJ_KESWA}


def get_archive_storage_root() -> Path:
    """Authoritative root directory for encrypted archive files (ARCHIVE_ROOT, falling back to PRIVATE_STORAGE_ROOT/archives)."""
    configured = getattr(settings, "ARCHIVE_ROOT", None)
    if configured:
        return Path(configured)
    return Path(settings.PRIVATE_STORAGE_ROOT) / "archives"


def resolve_archive_file_path(stored_relative_path: str) -> Path:
    """
    Resolve an archive package path with strict path-traversal protection and backward compatibility:
    1) Primary canonical location under settings.ARCHIVE_ROOT
    2) Legacy v0.7-v0.9.0 fallback under settings.PRIVATE_STORAGE_ROOT (for pre-existing archives)
    """
    rel = (stored_relative_path or "").strip()
    if not rel or rel.startswith("/") or "\\" in rel or ".." in Path(rel).parts:
        raise ValidationError(f"Path berkas arsip tidak aman: '{rel}'.")

    arc_root = get_archive_storage_root().resolve()
    priv_root = Path(settings.PRIVATE_STORAGE_ROOT).resolve()

    # Build safe candidate paths inside ARCHIVE_ROOT first, then legacy PRIVATE_STORAGE_ROOT
    stripped_rel = rel[len("archives/"):] if rel.startswith("archives/") else rel
    candidates: list[tuple[Path, Path]] = [
        (arc_root, (arc_root / stripped_rel).resolve()),
        (arc_root, (arc_root / rel).resolve()),
        (priv_root, (priv_root / rel).resolve()),
        (priv_root, (priv_root / "archives" / stripped_rel).resolve()),
    ]
    for base_dir, cand in candidates:
        if not str(cand).startswith(str(base_dir) + os.sep) and cand != base_dir:
            continue
        if cand.exists() and cand.is_file():
            return cand

    # Return canonical location under ARCHIVE_ROOT (caller checks existence)
    canonical = (arc_root / stripped_rel).resolve()
    if not str(canonical).startswith(str(arc_root) + os.sep) and canonical != arc_root:
        raise ValidationError("Path arsip keluar dari ARCHIVE_ROOT.")
    return canonical


def _safe_zip_member_name(name: str) -> None:
    if not name or name.startswith("/") or "\\" in name or ".." in Path(name).parts:
        raise ValidationError(f"Anggota ZIP arsip tidak aman (path traversal / ZIP slip ditolak): '{name}'.")


def _safe_private_dest(root: Path, rel_path: str) -> Path:
    clean = (rel_path or "").strip()
    if not clean or clean.startswith("/") or "\\" in clean or ".." in Path(clean).parts:
        raise ValidationError(f"Path tujuan lampiran tidak aman: '{clean}'.")
    root_resolved = root.resolve()
    dest = (root_resolved / clean).resolve()
    if not str(dest).startswith(str(root_resolved) + os.sep):
        raise ValidationError(f"Path tujuan lampiran keluar dari PRIVATE_STORAGE_ROOT: '{clean}'.")
    return dest


def _build_case_archive_zip(case: FollowUpCase) -> tuple[bytes, str, dict]:
    """Bundle complete case context into a ZIP archive + non-sensitive outer manifest (zero plaintext NIK/clinical notes)."""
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
    res_data = None
    if case.source_screening:
        scr = case.source_screening
        scr_data = {
            "screening_id": str(scr.id),
            "screening_code": scr.screening_code,
            "period_id": str(scr.period_id),
            "screening_date": scr.screening_date.isoformat() if scr.screening_date else None,
            "instrument_code": scr.instrument_code,
            "instrument_version": scr.instrument_version,
            "raw_responses": scr.raw_responses,
            "consent_status": scr.consent_status,
            "consent_source": scr.consent_source,
            "consent_timestamp": scr.consent_timestamp.isoformat() if scr.consent_timestamp else None,
            "consent_recorded_by_id": str(scr.consent_recorded_by_id) if scr.consent_recorded_by_id else None,
            "respondent_type": scr.respondent_type,
            "respondent_relationship": scr.respondent_relationship,
            "screening_purpose": scr.screening_purpose,
            "rescreening_reason": scr.rescreening_reason,
            "supplemental_indicators_approved": scr.supplemental_indicators_approved,
            "verification_status": scr.verification_status,
            "bnba_age_range": scr.bnba_age_range,
            "age_estimated": scr.age_estimated,
            "source": scr.source,
            "import_batch_code": scr.import_batch_code,
            "created_by_id": str(scr.created_by_id) if scr.created_by_id else None,
            "created_at": scr.created_at.isoformat(),
        }
        res_obj = case.source_result or ScreeningResult.objects.filter(screening=scr, is_latest=True).first()
        if res_obj:
            res_data = {
                "result_id": str(res_obj.id),
                "instrument_version": res_obj.instrument_version,
                "algorithm_version_id": str(res_obj.algorithm_version_id),
                "normalized_answers": res_obj.normalized_answers,
                "anxiety_category": res_obj.anxiety_category,
                "depression_category": res_obj.depression_category,
                "completion_status": res_obj.completion_status,
                "supplemental_completion_status": res_obj.supplemental_completion_status,
                "explanation": res_obj.explanation,
                "processing_status": res_obj.processing_status,
                "is_latest": res_obj.is_latest,
                "interpreted_at": res_obj.interpreted_at.isoformat() if res_obj.interpreted_at else None,
            }

    audit_refs = list(
        AuditLog.objects.filter(object_id=str(case.id))
        .order_by("created_at")
        .values("id", "action", "summary", "created_at")[:50]
    )
    serialized_audits = [
        {
            "id": str(a["id"]),
            "action": a["action"],
            "summary": a["summary"],
            "created_at": a["created_at"].isoformat(),
        }
        for a in audit_refs
    ]

    bundle = {
        "schema_version": ARCHIVE_BUNDLE_SCHEMA_VERSION,
        "case": {
            "case_id": str(case.id),
            "case_code": case.case_code,
            "reporting_period_id": str(case.reporting_period_id),
            "reporting_period_code": case.reporting_period.code,
            "reporting_period_year": case.reporting_period.year,
            "reporting_period_label": case.reporting_period.label,
            "status": case.status,
            "priority": case.priority,
            "case_category": case.case_category,
            "case_created_date": case.case_created_date.isoformat(),
            "source_algorithm_version_label": case.source_algorithm_version_label,
            "source_anxiety_category": case.source_anxiety_category,
            "source_depression_category": case.source_depression_category,
            "source_q7_q11_snapshot": case.source_q7_q11_snapshot,
            "safety_assessment_flag": case.safety_assessment_flag,
            "requires_human_priority_review": case.requires_human_priority_review,
            "assigned_staff_id": str(case.assigned_staff_id) if case.assigned_staff_id else None,
            "initial_notes": case.initial_notes,
            "closure_reason": case.closure_reason,
            "episode_number": case.episode_number,
            "created_by_id": str(case.created_by_id) if case.created_by_id else None,
            "updated_by_id": str(case.updated_by_id) if case.updated_by_id else None,
            "created_at": case.created_at.isoformat(),
        },
        "participant": {
            "participant_id": str(case.participant_id),
            "sijara_id": case.participant.sijara_id,
            "full_name": case.participant.full_name,
            "nik_status": case.participant.nik_status,
            "dob": case.participant.dob.isoformat() if case.participant.dob else None,
            "age_years": case.participant.age_years,
            "sex": case.participant.sex,
            "kelurahan": case.participant.kelurahan,
            "kecamatan": case.participant.kecamatan,
            "enrollments": enr_history,
        },
        "school": {
            "school_id": str(case.school_id),
            "npsn": case.school.npsn,
            "name": case.school.name,
        },
        "source_screening": scr_data,
        "source_result": res_data,
        "risk_indicators": [
            {
                "id": str(ri.id),
                "algorithm_version_id": str(ri.algorithm_version_id),
                "question_code": ri.question_code,
                "original_response": ri.original_response,
                "normalized_response": ri.normalized_response,
                "risk_category": ri.risk_category,
                "priority_status": ri.priority_status,
                "review_status": ri.review_status,
                "detected_at": ri.detected_at.isoformat() if ri.detected_at else None,
            }
            for ri in case.linked_risk_indicators.all()
        ],
        "status_history": [
            {
                "id": str(tr.id),
                "previous_status": tr.previous_status,
                "new_status": tr.new_status,
                "changed_by_id": str(tr.changed_by_id) if tr.changed_by_id else None,
                "reason": tr.reason,
                "is_reopen": tr.is_reopen,
                "created_at": tr.created_at.isoformat(),
            }
            for tr in case.status_transitions.all()
        ],
        "assignment_history": [
            {
                "id": str(a.id),
                "previous_staff_id": str(a.previous_staff_id) if a.previous_staff_id else None,
                "new_staff_id": str(a.new_staff_id) if a.new_staff_id else None,
                "assigned_by_id": str(a.assigned_by_id) if a.assigned_by_id else None,
                "notes": a.notes,
                "created_at": a.created_at.isoformat(),
            }
            for a in case.assignment_history.all()
        ],
        "follow_ups": [
            {
                "id": str(fu.id),
                "follow_up_code": fu.follow_up_code,
                "activity_date": fu.activity_date.isoformat(),
                "activity_type": fu.activity_type,
                "execution_status": fu.execution_status,
                "executor_name": fu.executor_name,
                "description": fu.description,
                "outcome": fu.outcome,
                "next_action": fu.next_action,
                "next_follow_up_date": fu.next_follow_up_date.isoformat() if fu.next_follow_up_date else None,
                "visibility": fu.visibility,
                "school_summary": fu.school_summary,
                "responsible_staff_id": str(fu.responsible_staff_id) if fu.responsible_staff_id else None,
                "created_by_id": str(fu.created_by_id) if fu.created_by_id else None,
                "created_at": fu.created_at.isoformat(),
            }
            for fu in case.follow_ups.all()
        ],
        "referrals": [
            {
                "id": str(rf.id),
                "referral_code": rf.referral_code,
                "referring_facility": rf.referring_facility,
                "destination_facility": rf.destination_facility,
                "facility_tier": rf.facility_tier,
                "referral_date": rf.referral_date.isoformat(),
                "referral_reason": rf.referral_reason,
                "status": rf.status,
                "responsible_staff_id": str(rf.responsible_staff_id) if rf.responsible_staff_id else None,
                "follow_up_result": rf.follow_up_result,
                "return_visit_date": rf.return_visit_date.isoformat() if rf.return_visit_date else None,
                "completion_status": rf.completion_status,
                "created_by_id": str(rf.created_by_id) if rf.created_by_id else None,
                "created_at": rf.created_at.isoformat(),
            }
            for rf in case.referrals.all()
        ],
        "school_support_authorizations": [
            {
                "id": str(sa.id),
                "school_id": str(sa.school_id),
                "guru_bk_trained_by_puskesmas": sa.guru_bk_trained_by_puskesmas,
                "puskesmas_feasibility_assessed": sa.puskesmas_feasibility_assessed,
                "school_capacity_verified": sa.school_capacity_verified,
                "status": sa.status,
                "authorized_by_id": str(sa.authorized_by_id) if sa.authorized_by_id else None,
                "authorized_at": sa.authorized_at.isoformat() if sa.authorized_at else None,
                "assigned_school_counselor_id": (
                    str(sa.assigned_school_counselor_id) if sa.assigned_school_counselor_id else None
                ),
                "sanitized_guidance_notes": sa.sanitized_guidance_notes,
                "monitoring_notes": sa.monitoring_notes,
                "return_referral_reason": sa.return_referral_reason,
                "return_referral_date": sa.return_referral_date.isoformat() if sa.return_referral_date else None,
                "created_at": sa.created_at.isoformat(),
            }
            for sa in case.school_support_authorizations.all()
        ],
        "attachments": [],
        "audit_references": serialized_audits,
    }

    zbuf = io.BytesIO()
    att_checksums = {}
    used_zip_entries: set[str] = set()
    with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as zf:
        for doc in case.documents.all().order_by("created_at", "id"):
            # Fail-closed verification BEFORE archiving: missing, tampered, downgraded, or undecryptable files ABORT archiving!
            verified = verify_stored_case_document(doc)
            raw_bytes = verified["raw_bytes"]
            plain_bytes = verified["plaintext_bytes"]

            # Preserve at-rest encryption inside the archive bundle (upgrade legacy plaintext to SIJARA_DOC_V1)
            if verified["is_encrypted"]:
                stored_bytes = raw_bytes
                enc_key_id = verified["encryption_key_id"]
                stored_sha = verified["stored_sha256"]
            else:
                stored_bytes, enc_key_id = encrypt_document_bytes(plain_bytes)
                stored_sha = sha256_hex(stored_bytes)

            safe_fname = Path(doc.original_filename or "lampiran.bin").name
            zip_entry = f"attachments/{doc.document_code}_{safe_fname}"
            if zip_entry in used_zip_entries:
                zip_entry = f"attachments/{doc.document_code}_{doc.id.hex[:8]}_{safe_fname}"
            _safe_zip_member_name(zip_entry)
            used_zip_entries.add(zip_entry)

            att_entry = {
                "id": str(doc.id),
                "document_code": doc.document_code,
                "original_filename": safe_fname,
                "stored_relative_path": doc.stored_relative_path,
                "mime_type": doc.mime_type,
                "file_extension": doc.file_extension,
                "file_size": len(plain_bytes),
                "sha256_hash": verified["plaintext_sha256"],
                "stored_sha256_hash": stored_sha,
                "is_encrypted": True,
                "encryption_key_id": enc_key_id,
                "description": doc.description,
                "visibility": doc.visibility,
                "is_sanitized_school_copy": doc.is_sanitized_school_copy,
                "is_current": doc.is_current,
                "replaces_document_id": str(doc.replaces_document_id) if doc.replaces_document_id else None,
                "source_document_id": str(doc.source_document_id) if doc.source_document_id else None,
                "uploaded_by_id": str(doc.uploaded_by_id) if doc.uploaded_by_id else None,
                "created_at": doc.created_at.isoformat() if doc.created_at else None,
                "zip_entry": zip_entry,
            }
            bundle["attachments"].append(att_entry)
            att_checksums[zip_entry] = stored_sha
            zf.writestr(zip_entry, stored_bytes)

        bundle_bytes = json.dumps(bundle, ensure_ascii=False, indent=2).encode("utf-8")
        inner_manifest = {
            "schema_version": ARCHIVE_BUNDLE_SCHEMA_VERSION,
            "case_code": case.case_code,
            "bundle_sha256": sha256_hex(bundle_bytes),
            "attachment_count": len(bundle["attachments"]),
            "attachment_checksums": att_checksums,
            "created_at": timezone.now().isoformat(),
        }
        zf.writestr("case_bundle.json", bundle_bytes)
        zf.writestr("inner_manifest.json", json.dumps(inner_manifest, indent=2).encode("utf-8"))

    zip_bytes = zbuf.getvalue()
    plain_sha = sha256_hex(zip_bytes)

    # Non-sensitive manifest stored in DB (ZERO plaintext NIK, ZERO clinical narratives!)
    non_sensitive_manifest = {
        "schema_version": ARCHIVE_BUNDLE_SCHEMA_VERSION,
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
    remove_operational_records: bool = False,
) -> ArchiveRecord:
    """
    Idempotently archive an unresolved expired case into AES-256-GCM encrypted private storage without closing it.
    Restricted to ADMIN and PJ_KESWA (NAKES is read-only for archives).
    When remove_operational_records=True, removes the expired operational case/screening rows after archive verification
    while preserving shared multi-year participants.
    """
    if not actor or not getattr(actor, "is_authenticated", False) or actor.role not in ARCHIVE_WRITE_ROLES:
        raise PermissionDenied("Hanya Administrator dan PJ Kesehatan Jiwa yang berwenang mengarsipkan kasus.")

    existing = ArchiveRecord.objects.filter(original_case_id=str(case.id), is_restored=False).first()
    if existing:
        if remove_operational_records:
            remove_archived_operational_case(actor=actor, archive_record=existing)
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
        schema_version=ARCHIVE_BUNDLE_SCHEMA_VERSION,
        non_sensitive_manifest=non_sensitive_manifest,
        created_by=actor,
    )
    arc.save()

    rel_path = Path(f"{arc.archive_code}.sijara.enc")
    arc_root = get_archive_storage_root()
    arc_root.mkdir(parents=True, exist_ok=True)
    abs_path = (arc_root / rel_path).resolve()
    if not str(abs_path).startswith(str(arc_root.resolve()) + os.sep):
        raise ValidationError("Path arsip keluar dari ARCHIVE_ROOT.")
    abs_path.write_bytes(envelope)
    try:
        os.chmod(abs_path, 0o600)
    except OSError:
        pass
    arc.stored_relative_path = rel_path.as_posix()
    arc.save(update_fields=["stored_relative_path"])

    # Verify newly written encrypted package (including EVERY attachment) before modifying operational state
    try:
        verify_and_read_archive(user=actor, archive_record=arc)
    except Exception:
        abs_path.unlink(missing_ok=True)
        raise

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

    if remove_operational_records:
        remove_archived_operational_case(actor=actor, archive_record=arc)

    return arc


@transaction.atomic
def remove_archived_operational_case(*, actor: User, archive_record: ArchiveRecord) -> dict:
    """
    Controlled removal of an expired operational FollowUpCase (and its unreferenced expired source screening)
    strictly AFTER encrypted archive verification. Preserves Participant (including shared multi-year participants).
    """
    if not actor or not getattr(actor, "is_authenticated", False) or actor.role not in ARCHIVE_WRITE_ROLES:
        raise PermissionDenied("Hanya Administrator dan PJ Kesehatan Jiwa yang berwenang memindahkan catatan operasional terarsip.")

    # Mandatory integrity verification before removing operational rows
    verify_and_read_archive(user=actor, archive_record=archive_record)

    case = FollowUpCase.objects.filter(id=archive_record.original_case_id).first()
    if case is None:
        return {"removed_case": False, "removed_screening": False}

    root = Path(settings.PRIVATE_STORAGE_ROOT)
    for doc in case.documents.all():
        p = root / doc.stored_relative_path
        if p.exists():
            p.unlink(missing_ok=True)

    source_scr = case.source_screening
    case.delete()

    removed_screening = False
    if source_scr and not FollowUpCase.objects.filter(source_screening=source_scr).exists():
        RiskIndicator.objects.filter(screening=source_scr).delete()
        ScreeningResult.objects.filter(screening=source_scr).delete()
        ScoringExecution.objects.filter(screening=source_scr).delete()
        source_scr.delete()
        removed_screening = True

    LifecycleEvent.objects.create(
        batch=archive_record.batch,
        event_type="archive.operational_removed",
        object_type="ArchiveRecord",
        object_id=str(archive_record.id),
        previous_state=LifecycleState.ARCHIVED,
        new_state=LifecycleState.ARCHIVED,
        summary=(
            f"Catatan operasional kasus {archive_record.original_case_code} dihapus terkontrol pasca-verifikasi arsip "
            f"{archive_record.archive_code} (peserta tetap dipertahankan)."
        ),
        actor=actor,
    )
    return {"removed_case": True, "removed_screening": removed_screening}


def verify_and_read_archive(*, user: User, archive_record: ArchiveRecord) -> tuple[bytes, dict]:
    """
    Verify outer SHA-256, AES-GCM tag, inner plaintext SHA-256, ZIP member safety (anti-ZIP-slip & no duplicates),
    and complete presence + AES-GCM + SHA-256 integrity of EVERY declared attachment (fail-closed).
    """
    if not user or not user.is_puskesmas_staff:
        raise PermissionDenied("Guru atau pengguna tidak berwenang dilarang mengakses arsip klinis.")

    abs_path = resolve_archive_file_path(archive_record.stored_relative_path)
    if not abs_path.exists():
        raise ValidationError("Berkas arsip terenkripsi tidak ditemukan di penyimpanan arsip privat.")

    envelope = abs_path.read_bytes()
    zip_bytes, _ = decrypt_archive_bytes(envelope, expected_encrypted_sha256=archive_record.encrypted_sha256)

    expected_plain = archive_record.non_sensitive_manifest.get("plaintext_package_sha256", "")
    if expected_plain and sha256_hex(zip_bytes) != expected_plain:
        raise ValidationError("Checksum SHA-256 paket arsip bagian dalam tidak cocok.")

    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except Exception as exc:
        raise ValidationError(f"Struktur ZIP arsip rusak: {exc}") from exc

    with zf:
        raw_names = zf.namelist()
        if len(raw_names) != len(set(raw_names)):
            raise ValidationError("Arsip tidak valid: ditemukan anggota ZIP duplikat.")
        for member_name in raw_names:
            _safe_zip_member_name(member_name)

        if "inner_manifest.json" not in raw_names or "case_bundle.json" not in raw_names:
            raise ValidationError("Arsip tidak lengkap: inner_manifest.json atau case_bundle.json tidak ditemukan.")

        inner_manifest = json.loads(zf.read("inner_manifest.json").decode("utf-8"))
        bundle_bytes = zf.read("case_bundle.json")
        if sha256_hex(bundle_bytes) != inner_manifest.get("bundle_sha256"):
            raise ValidationError("Checksum SHA-256 isi bundle kasus rusak.")
        bundle = json.loads(bundle_bytes.decode("utf-8"))

        declared_attachments = bundle.get("attachments", [])
        expected_count = archive_record.non_sensitive_manifest.get("attachment_count")
        if expected_count is not None and int(expected_count) != len(declared_attachments):
            raise ValidationError(
                f"Jumlah lampiran arsip tidak konsisten: manifest={expected_count}, bundle={len(declared_attachments)}."
            )
        inner_att_count = inner_manifest.get("attachment_count")
        if inner_att_count is not None and int(inner_att_count) != len(declared_attachments):
            raise ValidationError(
                f"Jumlah lampiran inner_manifest ({inner_att_count}) tidak cocok dengan bundle ({len(declared_attachments)})."
            )

        inner_checksums = inner_manifest.get("attachment_checksums") or {}
        for att in declared_attachments:
            zip_entry = att.get("zip_entry") or f"attachments/{att['document_code']}_{att['original_filename']}"
            _safe_zip_member_name(zip_entry)
            if zip_entry not in raw_names:
                raise ValidationError(
                    f"Arsip tidak lengkap (fail-closed): lampiran {att.get('document_code', zip_entry)} "
                    f"tidak ditemukan di dalam paket ZIP."
                )
            member_bytes = zf.read(zip_entry)
            member_sha = sha256_hex(member_bytes)

            # Check inner_manifest checksum (supports both v1.2 keyed by zip_entry and legacy v1.1 keyed by document_code)
            expected_member_sha = inner_checksums.get(zip_entry) or inner_checksums.get(att.get("document_code", ""))
            if expected_member_sha and member_sha != expected_member_sha:
                raise ValidationError(
                    f"Checksum penyimpanan lampiran {att.get('document_code')} tidak cocok dengan inner_manifest."
                )
            if att.get("stored_sha256_hash") and member_sha != att["stored_sha256_hash"]:
                raise ValidationError(
                    f"Checksum penyimpanan lampiran {att.get('document_code')} tidak cocok dengan metadata bundle."
                )

            # Enforce anti-downgrade, authenticate AES-GCM (current/previous key), and verify plaintext SHA-256
            allow_legacy_plain = not bool(att.get("is_encrypted", False))
            plain_bytes, _, _ = decrypt_document_bytes(
                member_bytes,
                allow_legacy_plaintext=allow_legacy_plain,
            )
            if att.get("sha256_hash") and sha256_hex(plain_bytes) != att["sha256_hash"]:
                raise ValidationError(
                    f"Checksum SHA-256 plaintext lampiran {att.get('document_code')} di dalam arsip tidak cocok."
                )

    return zip_bytes, bundle


def export_archive_for_download(*, user: User, archive_record: ArchiveRecord, justification: str) -> bytes:
    """
    Least-privilege full clinical archive export (ADMIN and PJ_KESWA only; NAKES & GURU blocked with 403).
    Requires explicit written justification, verifies full archive integrity, and logs AuditLog + LifecycleEvent
    (never storing clinical notes or raw NIK in audit metadata).
    """
    if not user or not getattr(user, "is_authenticated", False) or not user.is_approved or user.role not in ARCHIVE_WRITE_ROLES:
        record_audit(
            actor=user if getattr(user, "is_authenticated", False) else None,
            action="retention.archive_download_denied",
            object_type="ArchiveRecord",
            object_id=archive_record.id,
            summary=f"Menolak unduhan arsip klinis {archive_record.archive_code} (kewenangan tidak mencukupi)",
            metadata={"role": getattr(user, "role", "ANONYMOUS")},
        )
        raise PermissionDenied(
            "Hanya Administrator dan PJ Kesehatan Jiwa yang berwenang mengekspor/mengunduh paket arsip klinis penuh."
        )

    clean_reason = (justification or "").strip()
    if len(clean_reason) < 5:
        raise ValidationError("Justifikasi tertulis minimal 5 karakter wajib diisi untuk mengunduh arsip klinis.")

    zip_bytes, _ = verify_and_read_archive(user=user, archive_record=archive_record)

    LifecycleEvent.objects.create(
        batch=archive_record.batch,
        event_type="archive.downloaded",
        object_type="ArchiveRecord",
        object_id=str(archive_record.id),
        summary=f"Mengunduh paket arsip {archive_record.archive_code} oleh {user.role}",
        actor=user,
    )
    record_audit(
        actor=user,
        action="retention.archive_downloaded",
        object_type="ArchiveRecord",
        object_id=archive_record.id,
        summary=f"Mengunduh paket arsip klinis {archive_record.archive_code} ({archive_record.original_case_code})",
        metadata={
            "archive_code": archive_record.archive_code,
            "justification": clean_reason[:200],
            "result": "GRANTED",
        },
    )
    return zip_bytes


@transaction.atomic
def rotate_archive_record_key(*, admin_user: User, archive_record: ArchiveRecord) -> ArchiveRecord:
    if not admin_user or not admin_user.is_admin_role:
        raise PermissionDenied("Hanya Administrator yang berwenang melakukan rotasi kunci enkripsi arsip.")

    abs_path = resolve_archive_file_path(archive_record.stored_relative_path)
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


def _resolve_original_user(data: dict, field_key: str, *, legacy_fallback: User | None = None) -> User | None:
    """
    P09-06: Resolve original author/actor from archived bundle without impersonating the restorer.
    If the bundle explicitly records `field_key`, return that User (or None if deleted).
    Only falls back to `legacy_fallback` when reading older pre-RC3 bundles that omitted the field.
    """
    if field_key in data:
        uid = data.get(field_key)
        return User.objects.filter(id=uid).first() if uid else None
    return legacy_fallback


def _reconstruct_case_from_bundle(*, actor: User, archive_record: ArchiveRecord, zip_bytes: bytes, bundle: dict) -> FollowUpCase:
    """Reconstruct FollowUpCase, ScreeningRecord, ScreeningResult, RiskIndicators, FollowUps, Referrals, and Attachments from verified archive bundle."""
    c_data = bundle["case"]
    p_data = bundle["participant"]
    s_data = bundle["school"]

    orig_case_uuid = uuid.UUID(c_data["case_id"])
    orig_case_code = c_data["case_code"]
    if FollowUpCase.objects.filter(case_code=orig_case_code).exists():
        raise ValidationError(f"Kode kasus {orig_case_code} sudah ada di database operasional (mencegah penimpaan ID).")

    # 1. Resolve or reconstruct School
    school = School.objects.filter(id=s_data["school_id"]).first() or archive_record.school

    # 2. Resolve or reconstruct ReportingPeriod
    period = None
    if c_data.get("reporting_period_id"):
        period = ReportingPeriod.objects.filter(id=c_data["reporting_period_id"]).first()
    if period is None:
        yr = c_data.get("reporting_period_year") or archive_record.calendar_year
        code = c_data.get("reporting_period_code") or f"RESTORED-{yr}"
        period, _ = ReportingPeriod.objects.get_or_create(
            code=code,
            defaults={
                "year": yr,
                "label": c_data.get("reporting_period_label") or archive_record.period_label or f"Periode {yr}",
                "start_date": datetime.date(yr, 1, 1),
                "end_date": datetime.date(yr, 12, 31),
            },
        )

    # 3. Resolve or reconstruct Participant (preserving shared multi-year participant if still active)
    participant = Participant.objects.filter(id=p_data["participant_id"]).first()
    if participant is None:
        participant = Participant.objects.filter(sijara_id=p_data["sijara_id"]).first()
    if participant is None:
        participant = Participant.objects.create(
            id=uuid.UUID(p_data["participant_id"]),
            sijara_id=p_data["sijara_id"],
            full_name=p_data["full_name"],
            normalized_name=normalize_name(p_data["full_name"]),
            nik_status=p_data.get("nik_status") or Participant.NikStatus.TIDAK_TERSEDIA,
            dob=datetime.date.fromisoformat(p_data["dob"]) if p_data.get("dob") else None,
            age_years=p_data.get("age_years"),
            sex=p_data.get("sex") or "",
            kelurahan=p_data.get("kelurahan") or "",
            kecamatan=p_data.get("kecamatan") or "Cilandak",
        )
        for enr in p_data.get("enrollments", []):
            enr_school = School.objects.filter(id=enr["school_id"]).first() or school
            Enrollment.objects.get_or_create(
                participant=participant,
                school=enr_school,
                school_year=enr["school_year"],
                defaults={
                    "grade": enr.get("grade"),
                    "status": enr.get("status") or Enrollment.Status.AKTIF,
                    "is_current": bool(enr.get("is_current", False)),
                },
            )

    # 4. Reconstruct ScreeningRecord & ScreeningResult if absent
    scr_obj = None
    res_obj = None
    scr_data = bundle.get("source_screening")
    if scr_data:
        scr_uuid = uuid.UUID(scr_data["screening_id"])
        scr_obj = ScreeningRecord.objects.filter(id=scr_uuid).first()
        if scr_obj is None:
            if ScreeningRecord.objects.filter(screening_code=scr_data["screening_code"]).exists():
                raise ValidationError(
                    f"Kode skrining {scr_data['screening_code']} sudah ada di database operasional (mencegah konflik ID)."
                )
            scr_period = (
                ReportingPeriod.objects.filter(id=scr_data.get("period_id")).first()
                if scr_data.get("period_id")
                else period
            ) or period
            consent_rec_by = (
                User.objects.filter(id=scr_data["consent_recorded_by_id"]).first()
                if scr_data.get("consent_recorded_by_id")
                else None
            )
            scr_creator = _resolve_original_user(scr_data, "created_by_id", legacy_fallback=actor)
            scr_obj = ScreeningRecord.objects.create(
                id=scr_uuid,
                screening_code=scr_data["screening_code"],
                participant=participant,
                school=school,
                period=scr_period,
                screening_date=(
                    datetime.date.fromisoformat(scr_data["screening_date"])
                    if scr_data.get("screening_date")
                    else None
                ),
                instrument_code=scr_data.get("instrument_code") or "MMYS_10_18",
                instrument_version=scr_data.get("instrument_version") or "v1",
                raw_responses=scr_data.get("raw_responses") or {},
                consent_status=scr_data.get("consent_status") or ScreeningRecord.ConsentStatus.UNKNOWN,
                consent_source=scr_data.get("consent_source") or "",
                consent_timestamp=(
                    datetime.datetime.fromisoformat(scr_data["consent_timestamp"])
                    if scr_data.get("consent_timestamp")
                    else None
                ),
                consent_recorded_by=consent_rec_by,
                respondent_type=scr_data.get("respondent_type") or ScreeningRecord.RespondentType.UNSPECIFIED,
                respondent_relationship=scr_data.get("respondent_relationship") or "",
                screening_purpose=scr_data.get("screening_purpose") or ScreeningRecord.ScreeningPurpose.ANNUAL_ROUTINE,
                rescreening_reason=scr_data.get("rescreening_reason") or "",
                supplemental_indicators_approved=bool(scr_data.get("supplemental_indicators_approved", False)),
                verification_status=scr_data.get("verification_status") or ScreeningRecord.VerificationStatus.VERIFIED,
                bnba_age_range=scr_data.get("bnba_age_range") or "",
                age_estimated=bool(scr_data.get("age_estimated", False)),
                source=scr_data.get("source") or ScreeningRecord.Source.MANUAL,
                import_batch_code=scr_data.get("import_batch_code") or "",
                created_by=scr_creator,
            )
            if scr_data.get("created_at"):
                ScreeningRecord.objects.filter(pk=scr_obj.pk).update(
                    created_at=datetime.datetime.fromisoformat(scr_data["created_at"])
                )
                scr_obj.refresh_from_db()

        res_data = bundle.get("source_result")
        if res_data:
            res_uuid = uuid.UUID(res_data["result_id"])
            res_obj = ScreeningResult.objects.filter(id=res_uuid).first()
            if res_obj is None:
                # P09-06: Fail-closed if exact original AlgorithmVersion is unavailable
                algo = AlgorithmVersion.objects.filter(id=res_data["algorithm_version_id"]).first()
                if algo is None:
                    raise ValidationError(
                        f"Restorasi arsip dibatalkan (fail-closed): versi algoritma asli "
                        f"({res_data['algorithm_version_id']}) tidak ditemukan di database."
                    )
                res_obj = ScreeningResult.objects.create(
                    id=res_uuid,
                    screening=scr_obj,
                    instrument_version=res_data.get("instrument_version") or scr_obj.instrument_version,
                    algorithm_version=algo,
                    normalized_answers=res_data.get("normalized_answers") or {},
                    anxiety_category=res_data.get("anxiety_category") or ScreeningResult.Category.NORMAL,
                    depression_category=res_data.get("depression_category") or ScreeningResult.Category.NORMAL,
                    completion_status=res_data.get("completion_status") or ScreeningResult.CompletionStatus.COMPLETE,
                    supplemental_completion_status=(
                        res_data.get("supplemental_completion_status")
                        or ScreeningResult.SupplementalCompletionStatus.NOT_RECORDED
                    ),
                    explanation=res_data.get("explanation") or "",
                    processing_status=res_data.get("processing_status") or "PROCESSED",
                    is_latest=bool(res_data.get("is_latest", True)),
                )
                if res_data.get("interpreted_at"):
                    ScreeningResult.objects.filter(pk=res_obj.pk).update(
                        interpreted_at=datetime.datetime.fromisoformat(res_data["interpreted_at"])
                    )
                    res_obj.refresh_from_db()

    # 5. Reconstruct FollowUpCase with original UUID, case_code, creator & timestamp
    assigned_staff = (
        User.objects.filter(id=c_data["assigned_staff_id"]).first()
        if c_data.get("assigned_staff_id")
        else None
    )
    case_creator = _resolve_original_user(c_data, "created_by_id", legacy_fallback=actor)
    case = FollowUpCase.objects.create(
        id=orig_case_uuid,
        case_code=orig_case_code,
        participant=participant,
        school=school,
        source_screening=scr_obj,
        source_result=res_obj,
        reporting_period=period,
        source_algorithm_version_label=c_data.get("source_algorithm_version_label") or archive_record.algorithm_version_label,
        source_anxiety_category=c_data.get("source_anxiety_category") or "",
        source_depression_category=c_data.get("source_depression_category") or "",
        source_q7_q11_snapshot=c_data.get("source_q7_q11_snapshot") or {},
        safety_assessment_flag=bool(c_data.get("safety_assessment_flag", False)),
        requires_human_priority_review=bool(c_data.get("requires_human_priority_review", True)),
        case_created_date=datetime.date.fromisoformat(c_data["case_created_date"]),
        case_category=c_data.get("case_category") or FollowUpCase.Category.SCREENING_FOLLOW_UP,
        status=c_data.get("status") or FollowUpCase.Status.PENDING_REVIEW,
        priority=c_data.get("priority") or FollowUpCase.Priority.UNASSIGNED_REVIEW,
        assigned_staff=assigned_staff,
        initial_notes=c_data.get("initial_notes") or "",
        closure_reason=c_data.get("closure_reason") or "",
        episode_number=int(c_data.get("episode_number") or 1),
        is_archived=False,
        archived_at=None,
        created_by=case_creator,
        updated_by=actor,
    )
    if c_data.get("created_at"):
        FollowUpCase.objects.filter(pk=case.pk).update(
            created_at=datetime.datetime.fromisoformat(c_data["created_at"])
        )
        case.refresh_from_db()

    # 6. Reconstruct RiskIndicators, Status History, Assignments, FollowUps, Referrals, SchoolSupportAuthorizations, and Attachments
    if scr_obj and res_obj:
        for ri in bundle.get("risk_indicators", []):
            ri_id = uuid.UUID(ri["id"]) if ri.get("id") else uuid.uuid4()
            ri_algo = (
                AlgorithmVersion.objects.filter(id=ri["algorithm_version_id"]).first()
                if ri.get("algorithm_version_id")
                else res_obj.algorithm_version
            )
            if ri_algo is None:
                raise ValidationError(
                    f"Restorasi arsip dibatalkan (fail-closed): versi algoritma indikator risiko "
                    f"({ri.get('algorithm_version_id')}) tidak ditemukan di database."
                )
            ri_obj, _ = RiskIndicator.objects.get_or_create(
                id=ri_id,
                defaults={
                    "screening": scr_obj,
                    "result": res_obj,
                    "algorithm_version": ri_algo,
                    "question_code": ri["question_code"],
                    "original_response": ri.get("original_response") or "",
                    "normalized_response": ri.get("normalized_response") or "Ya",
                    "risk_category": ri.get("risk_category") or "RISK",
                    "priority_status": ri.get("priority_status") or "CLINICAL_REVIEW_REQUIRED",
                    "review_status": ri.get("review_status") or RiskIndicator.ReviewStatus.OPEN,
                },
            )
            if ri.get("detected_at"):
                RiskIndicator.objects.filter(pk=ri_obj.pk).update(
                    detected_at=datetime.datetime.fromisoformat(ri["detected_at"])
                )
            case.linked_risk_indicators.add(ri_obj)

    for tr in bundle.get("status_history", []):
        tr_changed_by = _resolve_original_user(tr, "changed_by_id", legacy_fallback=actor)
        tr_obj = CaseStatusTransition.objects.create(
            case=case,
            previous_status=tr["previous_status"],
            new_status=tr["new_status"],
            changed_by=tr_changed_by,
            reason=tr.get("reason") or "Restorasi dari arsip terenkripsi",
            is_reopen=bool(tr.get("is_reopen", False)),
        )
        if tr.get("created_at"):
            CaseStatusTransition.objects.filter(pk=tr_obj.pk).update(
                created_at=datetime.datetime.fromisoformat(tr["created_at"])
            )

    for a in bundle.get("assignment_history", []):
        new_s = User.objects.filter(id=a["new_staff_id"]).first() if a.get("new_staff_id") else None
        prev_s = User.objects.filter(id=a["previous_staff_id"]).first() if a.get("previous_staff_id") else None
        asgn_by = _resolve_original_user(a, "assigned_by_id", legacy_fallback=actor)
        a_obj = CaseAssignmentHistory.objects.create(
            case=case,
            previous_staff=prev_s,
            new_staff=new_s,
            assigned_by=asgn_by,
            notes=a.get("notes") or "",
        )
        if a.get("created_at"):
            CaseAssignmentHistory.objects.filter(pk=a_obj.pk).update(
                created_at=datetime.datetime.fromisoformat(a["created_at"])
            )

    for fu in bundle.get("follow_ups", []):
        if not FollowUpRecord.objects.filter(follow_up_code=fu["follow_up_code"]).exists():
            resp_s = User.objects.filter(id=fu["responsible_staff_id"]).first() if fu.get("responsible_staff_id") else None
            fu_creator = _resolve_original_user(fu, "created_by_id", legacy_fallback=actor)
            fu_uuid = uuid.UUID(fu["id"]) if fu.get("id") else uuid.uuid4()
            if FollowUpRecord.objects.filter(id=fu_uuid).exists():
                fu_uuid = uuid.uuid4()
            fu_obj = FollowUpRecord.objects.create(
                id=fu_uuid,
                follow_up_code=fu["follow_up_code"],
                case=case,
                activity_date=datetime.date.fromisoformat(fu["activity_date"]),
                activity_type=fu["activity_type"],
                execution_status=fu.get("execution_status") or FollowUpRecord.ExecutionStatus.COMPLETED,
                executor_name=fu.get("executor_name") or "",
                description=fu["description"],
                outcome=fu.get("outcome") or "",
                next_action=fu.get("next_action") or "",
                next_follow_up_date=(
                    datetime.date.fromisoformat(fu["next_follow_up_date"])
                    if fu.get("next_follow_up_date")
                    else None
                ),
                visibility=fu.get("visibility") or "HEALTHCARE_ONLY",
                school_summary=fu.get("school_summary") or "",
                responsible_staff=resp_s,
                created_by=fu_creator,
            )
            if fu.get("created_at"):
                FollowUpRecord.objects.filter(pk=fu_obj.pk).update(
                    created_at=datetime.datetime.fromisoformat(fu["created_at"])
                )

    for rf in bundle.get("referrals", []):
        if not ReferralRecord.objects.filter(referral_code=rf["referral_code"]).exists():
            ref_staff = (
                User.objects.filter(id=rf["responsible_staff_id"]).first()
                if rf.get("responsible_staff_id")
                else None
            )
            rf_creator = _resolve_original_user(rf, "created_by_id", legacy_fallback=actor)
            rf_uuid = uuid.UUID(rf["id"]) if rf.get("id") else uuid.uuid4()
            if ReferralRecord.objects.filter(id=rf_uuid).exists():
                rf_uuid = uuid.uuid4()
            rf_obj = ReferralRecord.objects.create(
                id=rf_uuid,
                referral_code=rf["referral_code"],
                case=case,
                referring_facility=rf.get("referring_facility") or "Puskesmas Kecamatan Cilandak",
                destination_facility=rf["destination_facility"],
                facility_tier=rf.get("facility_tier") or ReferralRecord.FacilityTier.FKTL,
                referral_date=datetime.date.fromisoformat(rf["referral_date"]),
                referral_reason=rf.get("referral_reason") or "Restorasi arsip kasus",
                status=rf["status"],
                responsible_staff=ref_staff,
                follow_up_result=rf.get("follow_up_result") or "",
                return_visit_date=(
                    datetime.date.fromisoformat(rf["return_visit_date"])
                    if rf.get("return_visit_date")
                    else None
                ),
                completion_status=rf.get("completion_status") or "OPEN",
                created_by=rf_creator,
            )
            if rf.get("created_at"):
                ReferralRecord.objects.filter(pk=rf_obj.pk).update(
                    created_at=datetime.datetime.fromisoformat(rf["created_at"])
                )

    for sa in bundle.get("school_support_authorizations", []):
        sa_id = uuid.UUID(sa["id"]) if sa.get("id") else uuid.uuid4()
        auth_by = User.objects.filter(id=sa["authorized_by_id"]).first() if sa.get("authorized_by_id") else None
        counselor = (
            User.objects.filter(id=sa["assigned_school_counselor_id"]).first()
            if sa.get("assigned_school_counselor_id")
            else None
        )
        SchoolSupportAuthorization.objects.get_or_create(
            id=sa_id,
            defaults={
                "case": case,
                "school": school,
                "guru_bk_trained_by_puskesmas": bool(sa.get("guru_bk_trained_by_puskesmas", False)),
                "puskesmas_feasibility_assessed": bool(sa.get("puskesmas_feasibility_assessed", False)),
                "school_capacity_verified": bool(sa.get("school_capacity_verified", False)),
                "status": sa.get("status") or SchoolSupportAuthorization.Status.AUTHORIZED,
                "authorized_by": auth_by,
                "authorized_at": (
                    datetime.datetime.fromisoformat(sa["authorized_at"])
                    if sa.get("authorized_at")
                    else None
                ),
                "assigned_school_counselor": counselor,
                "sanitized_guidance_notes": sa.get("sanitized_guidance_notes") or "",
                "monitoring_notes": sa.get("monitoring_notes") or "",
                "return_referral_reason": sa.get("return_referral_reason") or "",
                "return_referral_date": (
                    datetime.date.fromisoformat(sa["return_referral_date"])
                    if sa.get("return_referral_date")
                    else None
                ),
            },
        )

    # Restore attachment binaries from encrypted ZIP into PRIVATE_STORAGE_ROOT with atomic file rollback & encryption preserved
    root = Path(settings.PRIVATE_STORAGE_ROOT)
    written_files: list[Path] = []
    restored_docs_by_old_id: dict[str, CaseDocument] = {}
    pending_links: list[tuple[CaseDocument, str | None, str | None]] = []

    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            names_set = set(zf.namelist())
            for att in bundle.get("attachments", []):
                zip_entry = att.get("zip_entry") or f"attachments/{att['document_code']}_{att['original_filename']}"
                _safe_zip_member_name(zip_entry)
                if zip_entry not in names_set:
                    raise ValidationError(
                        f"Lampiran {att.get('document_code', zip_entry)} tidak ditemukan dalam arsip; restorasi dibatalkan."
                    )

                member_bytes = zf.read(zip_entry)
                allow_legacy_plain = not bool(att.get("is_encrypted", False))
                plain_bytes, was_encrypted, enc_key_id = decrypt_document_bytes(
                    member_bytes,
                    allow_legacy_plaintext=allow_legacy_plain,
                )
                plain_sha = sha256_hex(plain_bytes)
                if att.get("sha256_hash") and plain_sha != att["sha256_hash"]:
                    raise ValidationError(
                        f"Checksum SHA-256 lampiran {att['document_code']} di dalam arsip tidak cocok."
                    )

                # Always persist restored documents encrypted at rest (preserving SIJARA_DOC_V1 or encrypting legacy bytes)
                if was_encrypted and is_encrypted_document_bytes(member_bytes):
                    final_stored_bytes = member_bytes
                    final_key_id = enc_key_id or att.get("encryption_key_id") or ""
                else:
                    final_stored_bytes, final_key_id = encrypt_document_bytes(plain_bytes)
                final_stored_sha = sha256_hex(final_stored_bytes)

                safe_name = Path(att["original_filename"]).name
                rel_path = att.get("stored_relative_path") or f"case_documents/{case.case_code}/{att['document_code']}_{safe_name}"
                dest = _safe_private_dest(root, rel_path)
                if dest.exists():
                    # Avoid silently overwriting an existing unrelated file on disk
                    existing_sha = sha256_hex(dest.read_bytes())
                    if existing_sha != final_stored_sha:
                        rel_path = f"case_documents/{case.case_code}/restored_{uuid.uuid4().hex[:12]}_{safe_name}"
                        dest = _safe_private_dest(root, rel_path)

                if not dest.exists():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(final_stored_bytes)
                    try:
                        os.chmod(dest, 0o600)
                    except OSError:
                        pass
                    written_files.append(dest)

                existing_doc = CaseDocument.objects.filter(document_code=att["document_code"]).first()
                if existing_doc is not None:
                    raise ValidationError(
                        f"Kode dokumen {att['document_code']} sudah ada di database operasional (mencegah penimpaan dokumen)."
                    )

                doc_uuid = uuid.UUID(att["id"]) if att.get("id") else uuid.uuid4()
                if CaseDocument.objects.filter(id=doc_uuid).exists():
                    doc_uuid = uuid.uuid4()

                doc_uploader = _resolve_original_user(att, "uploaded_by_id", legacy_fallback=actor)
                doc_obj = CaseDocument.objects.create(
                    id=doc_uuid,
                    document_code=att["document_code"],
                    case=case,
                    original_filename=safe_name[:255],
                    stored_relative_path=rel_path,
                    mime_type=att.get("mime_type") or "application/octet-stream",
                    file_extension=att.get("file_extension") or Path(safe_name).suffix.lower() or ".bin",
                    file_size=len(plain_bytes),
                    sha256_hash=plain_sha,
                    is_encrypted=True,
                    encryption_key_id=final_key_id,
                    stored_sha256_hash=final_stored_sha,
                    description=att.get("description") or "",
                    visibility=att.get("visibility") or "HEALTHCARE_ONLY",
                    is_sanitized_school_copy=bool(att.get("is_sanitized_school_copy", False)),
                    is_current=bool(att.get("is_current", True)),
                    uploaded_by=doc_uploader,
                )
                if att.get("created_at"):
                    CaseDocument.objects.filter(pk=doc_obj.pk).update(
                        created_at=datetime.datetime.fromisoformat(att["created_at"])
                    )
                if att.get("id"):
                    restored_docs_by_old_id[str(att["id"])] = doc_obj
                pending_links.append((doc_obj, att.get("replaces_document_id"), att.get("source_document_id")))

        # Re-link multi-version document chains & sanitized school copy source links
        for doc_obj, rep_id, src_id in pending_links:
            upd = []
            if rep_id and rep_id in restored_docs_by_old_id:
                doc_obj.replaces_document = restored_docs_by_old_id[rep_id]
                upd.append("replaces_document")
            if src_id and src_id in restored_docs_by_old_id:
                doc_obj.source_document = restored_docs_by_old_id[src_id]
                upd.append("source_document")
            if upd:
                doc_obj.save(update_fields=upd)

        # Final post-write verification of EVERY restored document before returning success
        for doc_obj in case.documents.all():
            verify_stored_case_document(doc_obj, private_storage_root=root)

    except Exception:
        for fpath in written_files:
            fpath.unlink(missing_ok=True)
        raise

    return case


@transaction.atomic
def restore_archived_case(*, actor: User, archive_record: ArchiveRecord, reason: str) -> FollowUpCase:
    """
    Controlled archive restoration (ADMIN and PJ_KESWA only).
    Supports BOTH unarchiving an in-place archived record AND full reconstruction from the encrypted archive package
    when the original operational Case/Screening records were removed from the database.
    Preserves original Case ID, Screening ID, algorithm version, and audit history; prevents duplicate restoration.
    """
    if not actor or not getattr(actor, "is_authenticated", False) or actor.role not in ARCHIVE_WRITE_ROLES:
        raise PermissionDenied("Hanya Administrator dan PJ Kesehatan Jiwa yang berwenang merestorasi arsip klinis.")
    if not (reason or "").strip():
        raise ValidationError("Alasan tertulis wajib diisi untuk restorasi arsip.")

    # Row-level lock prevents concurrent duplicate restorations of the same archive
    archive_record = ArchiveRecord.objects.select_for_update().get(pk=archive_record.pk)
    if archive_record.is_restored:
        raise ValidationError(f"Arsip {archive_record.archive_code} sudah pernah direstorasi (pencegahan duplikasi).")

    # Verify full encryption, ZIP structure & EVERY attachment integrity BEFORE modifying DB/files
    zip_bytes, bundle = verify_and_read_archive(user=actor, archive_record=archive_record)

    case = FollowUpCase.objects.select_for_update().filter(id=archive_record.original_case_id).first()
    if case is not None:
        if not case.is_archived:
            raise ValidationError(f"Kasus {case.case_code} sudah berada dalam status aktif (mencegah duplikasi).")
        # Verify all active in-place attachments exist and pass AES-GCM + SHA-256 verification before marking restored
        for doc_obj in case.documents.all():
            verify_stored_case_document(doc_obj)
        case.is_archived = False
        case.updated_by = actor
        case.save(update_fields=["is_archived", "updated_by", "updated_at"])
        mode_note = "unarchive operasional"
    else:
        case = _reconstruct_case_from_bundle(
            actor=actor,
            archive_record=archive_record,
            zip_bytes=zip_bytes,
            bundle=bundle,
        )
        mode_note = "rekonstruksi penuh dari paket arsip terenkripsi"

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
        summary=f"Restorasi arsip {archive_record.archive_code} ({mode_note}) -> kasus asli {case.case_code}",
        actor=actor,
    )
    record_audit(
        actor=actor,
        action="retention.archive_restored",
        object_type="ArchiveRecord",
        object_id=archive_record.id,
        summary=f"Merestorasi arsip {archive_record.archive_code} ({mode_note}, kasus {case.case_code}): {reason.strip()[:120]}",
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
