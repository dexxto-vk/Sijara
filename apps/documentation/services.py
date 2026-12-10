"""Follow-up documentation services, strict private file validation (Pillow + pypdf), AES-256-GCM at-rest encryption, and separate sanitized school copies."""
import datetime
import hashlib
import hmac
import io
import os
import uuid
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from PIL import Image, UnidentifiedImageError
from pypdf import PdfReader
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from apps.accounts.models import User
from apps.audit.services import record_audit
from apps.cases.models import FollowUpCase, ReferralRecord
from apps.core.security import resolve_safe_private_path
from apps.documentation.models import CaseDocument, FollowUpRecord, Visibility
from apps.schools.selectors import authorized_school_ids
from config.settings.crypto_keys import resolve_previous_domain_keys

MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_PDF_BYTES = 10 * 1024 * 1024   # 10 MB
MAX_IMAGE_PIXELS = 25_000_000      # 25 MP decompression-bomb guard
DOC_ENVELOPE_PREFIX = b"SIJARA_DOC_V1:"

ALLOWED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
ALLOWED_PDF_EXTS = {".pdf"}
FORBIDDEN_EXTS = {
    ".exe", ".bat", ".cmd", ".sh", ".ps1", ".js", ".mjs", ".py", ".php",
    ".html", ".htm", ".svg", ".dll", ".msi", ".apk", ".jar", ".zip",
}


def validate_attachment_file(*, file_bytes: bytes, original_filename: str) -> tuple[str, str]:
    """
    Validate file extension, size limits, magic bytes, and actual binary structure via Pillow / pypdf.
    Returns (normalized_ext, mime_type).
    """
    if not file_bytes:
        raise ValidationError("Berkas lampiran kosong.")

    clean_name = Path(original_filename or "").name
    ext = Path(clean_name).suffix.lower()
    if ext in FORBIDDEN_EXTS or (ext not in ALLOWED_IMAGE_EXTS and ext not in ALLOWED_PDF_EXTS):
        raise ValidationError("Tipe berkas tidak diizinkan. Hanya gambar (JPG, PNG, WEBP) atau PDF yang diterima.")

    size = len(file_bytes)
    if ext in ALLOWED_IMAGE_EXTS:
        if size > MAX_IMAGE_BYTES:
            raise ValidationError("Ukuran gambar melebihi batas maksimum 5 MB.")
        is_jpeg = file_bytes.startswith(b"\xff\xd8\xff")
        is_png = file_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        is_webp = len(file_bytes) >= 12 and file_bytes[:4] == b"RIFF" and file_bytes[8:12] == b"WEBP"
        if not (is_jpeg or is_png or is_webp):
            raise ValidationError("Signature berkas gambar tidak cocok (berkas rusak atau disamarkan).")
        try:
            with Image.open(io.BytesIO(file_bytes)) as img:
                if (img.width * img.height) > MAX_IMAGE_PIXELS:
                    raise ValidationError("Resolusi gambar melebihi batas keamanan maksimum (25 megapiksel).")
                img.verify()
            with Image.open(io.BytesIO(file_bytes)) as img2:
                if (img2.width * img2.height) > MAX_IMAGE_PIXELS:
                    raise ValidationError("Resolusi gambar melebihi batas keamanan maksimum (25 megapiksel).")
                img2.load()
                fmt = (img2.format or "").upper()
        except ValidationError:
            raise
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError) as exc:
            raise ValidationError(f"Berkas gambar tidak valid: {exc}") from exc

        if fmt == "JPEG":
            return ".jpg", "image/jpeg"
        if fmt == "PNG":
            return ".png", "image/png"
        if fmt == "WEBP":
            return ".webp", "image/webp"
        raise ValidationError("Format gambar tidak didukung setelah verifikasi konten.")

    # PDF validation via magic bytes + pypdf structural parser
    if size > MAX_PDF_BYTES:
        raise ValidationError("Ukuran berkas PDF melebihi batas maksimum 10 MB.")
    if not file_bytes.startswith(b"%PDF-"):
        raise ValidationError("Signature berkas PDF tidak valid (berkas rusak atau disamarkan).")
    try:
        reader = PdfReader(io.BytesIO(file_bytes), strict=True)
        if len(reader.pages) < 1:
            raise ValidationError("Berkas PDF tidak memiliki halaman yang terbaca.")
    except ValidationError:
        raise
    except Exception as exc:
        raise ValidationError(f"Struktur berkas PDF tidak valid atau rusak: {exc}") from exc

    return ".pdf", "application/pdf"


def _strip_image_metadata(file_bytes: bytes, ext: str) -> bytes:
    """Re-encode image via Pillow to strip EXIF/GPS metadata for sanitized derivatives."""
    out = io.BytesIO()
    with Image.open(io.BytesIO(file_bytes)) as img:
        clean = img.convert("RGB") if ext == ".jpg" else img.copy()
        fmt = "JPEG" if ext == ".jpg" else ("PNG" if ext == ".png" else "WEBP")
        clean.save(out, format=fmt)
    return out.getvalue()


def _generate_sanitized_school_pdf(*, case: FollowUpCase, summary_text: str, author_name: str) -> bytes:
    """Generate a clean, separate PDF derivative for school coordination without Q7-Q11, NIK, or clinical notes."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    y = height - 60
    c.setFont("Helvetica-Bold", 13)
    c.drawString(50, y, "SIJARA — Arahan Koordinasi Sekolah (Salinan Tersanitasi)")
    y -= 20
    c.setFont("Helvetica", 9)
    c.drawString(50, y, "Puskesmas Kecamatan Cilandak · Dokumen khusus koordinasi sekolah tanpa detail klinis rahasia")
    y -= 28
    c.setFont("Helvetica-Bold", 10)
    c.drawString(50, y, f"Sekolah: {case.school.name}")
    y -= 16
    c.drawString(50, y, f"Nama Siswa: {case.participant.full_name}")
    y -= 16
    c.drawString(50, y, f"Tanggal Diterbitkan: {timezone.localdate().strftime('%d/%m/%Y')} · Oleh: {author_name}")
    y -= 24
    c.setFont("Helvetica-Bold", 10)
    c.drawString(50, y, "Arahan / Ringkasan Dukungan Sekolah:")
    y -= 16
    c.setFont("Helvetica", 10)
    for line in (summary_text or "Perlu evaluasi / tindak lanjut Puskesmas.").splitlines():
        c.drawString(50, y, line[:95])
        y -= 14
        if y < 60:
            c.showPage()
            y = height - 60
    c.save()
    return buf.getvalue()


def _derive_doc_key(raw_key: str) -> bytes:
    return hmac.new(raw_key.encode("utf-8"), b"sijara:case-doc-aes256gcm:v1", hashlib.sha256).digest()


def _get_doc_decryption_candidates(envelope_key_id: str | None = None) -> list[str]:
    """Collect active and previous archive/document encryption keys (supporting kid:secret and SIJARA_MASTER_KEY_PREVIOUS)."""
    active_key_id = (getattr(settings, "ARCHIVE_ENCRYPTION_KEY_ID", "ak1") or "ak1").strip()
    active_key = getattr(settings, "ARCHIVE_ENCRYPTION_KEY", "") or settings.SECRET_KEY

    by_kid: dict[str, str] = {active_key_id: active_key}
    ordered: list[str] = []

    env_snapshot = {
        "ARCHIVE_ENCRYPTION_KEY_PREVIOUS": str(getattr(settings, "ARCHIVE_ENCRYPTION_KEY_PREVIOUS", "") or ""),
        "SIJARA_MASTER_KEY_PREVIOUS": str(
            getattr(settings, "SIJARA_MASTER_KEY_PREVIOUS", "") or os.environ.get("SIJARA_MASTER_KEY_PREVIOUS", "")
        ),
    }
    prev_pairs = resolve_previous_domain_keys(env_snapshot, "ARCHIVE_ENCRYPTION_KEY")
    for kid, kval in prev_pairs:
        if kid and kid not in by_kid:
            by_kid[kid] = kval

    if envelope_key_id and envelope_key_id in by_kid:
        ordered.append(by_kid[envelope_key_id])
    if active_key not in ordered:
        ordered.append(active_key)
    for _, kval in prev_pairs:
        if kval not in ordered:
            ordered.append(kval)
    return ordered


def is_encrypted_document_bytes(stored_bytes: bytes) -> bool:
    return bool(stored_bytes and stored_bytes.startswith(DOC_ENVELOPE_PREFIX))


def parse_document_envelope_key_id(stored_bytes: bytes) -> str | None:
    if not is_encrypted_document_bytes(stored_bytes):
        return None
    rest = stored_bytes[len(DOC_ENVELOPE_PREFIX):]
    sep_idx = rest.find(b":")
    if sep_idx <= 0:
        return None
    try:
        return rest[:sep_idx].decode("ascii", errors="strict")
    except UnicodeDecodeError:
        return None


def encrypt_document_bytes(plain_bytes: bytes) -> tuple[bytes, str]:
    """Encrypt private case document payload at rest using AES-256-GCM (SIJARA_DOC_V1). Returns (envelope, key_id)."""
    key_id = (getattr(settings, "ARCHIVE_ENCRYPTION_KEY_ID", "ak1") or "ak1").strip()
    raw_key = getattr(settings, "ARCHIVE_ENCRYPTION_KEY", "") or settings.SECRET_KEY
    nonce = os.urandom(12)
    aad = f"SIJARA_DOC_V1:{key_id}".encode()
    ct = AESGCM(_derive_doc_key(raw_key)).encrypt(nonce, plain_bytes, aad)
    return DOC_ENVELOPE_PREFIX + key_id.encode("ascii") + b":" + nonce + ct, key_id


def _encrypt_document_bytes(plain_bytes: bytes) -> bytes:
    """Backward-compatible wrapper returning encrypted SIJARA_DOC_V1 bytes."""
    envelope, _ = encrypt_document_bytes(plain_bytes)
    return envelope


def decrypt_document_bytes(
    stored_bytes: bytes,
    *,
    allow_legacy_plaintext: bool = True,
) -> tuple[bytes, bool, str | None]:
    """
    Authenticate & decrypt SIJARA_DOC_V1 envelope (supports active + previous keys and SIJARA_MASTER_KEY_PREVIOUS).
    Returns (plaintext_bytes, was_encrypted, key_id_or_None).
    Rejects plaintext if allow_legacy_plaintext=False (anti-downgrade protection).
    """
    if not stored_bytes.startswith(DOC_ENVELOPE_PREFIX):
        if not allow_legacy_plaintext:
            raise ValidationError(
                "Penurunan format enkripsi dokumen privat ke plaintext ditolak (fail-closed)."
            )
        return stored_bytes, False, None

    rest = stored_bytes[len(DOC_ENVELOPE_PREFIX):]
    sep_idx = rest.find(b":")
    if sep_idx <= 0 or len(rest) < sep_idx + 1 + 12 + 16:
        raise ValidationError("Format enkripsi berkas dokumen privat tidak valid.")
    try:
        key_id = rest[:sep_idx].decode("ascii", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValidationError("Header key_id enkripsi dokumen privat tidak valid.") from exc

    body = rest[sep_idx + 1:]
    nonce, ct = body[:12], body[12:]
    aad = f"SIJARA_DOC_V1:{key_id}".encode()

    for cand in _get_doc_decryption_candidates(envelope_key_id=key_id):
        try:
            plain = AESGCM(_derive_doc_key(cand)).decrypt(nonce, ct, aad)
            return plain, True, key_id
        except InvalidTag:
            continue
    raise ValidationError("Gagal mendekripsi dokumen privat (kunci tidak cocok atau berkas rusak).")


def _decrypt_document_bytes(stored_bytes: bytes) -> bytes:
    """Backward-compatible wrapper returning decrypted plaintext bytes."""
    plain, _, _ = decrypt_document_bytes(stored_bytes, allow_legacy_plaintext=True)
    return plain


def verify_stored_case_document(
    doc: CaseDocument,
    *,
    private_storage_root: Path | None = None,
    stored_bytes: bytes | None = None,
) -> dict:
    """
    Centralized fail-closed document verification used by downloads, reconcile_deletions (--verify-attachments),
    restore.sh, archive creation, and archive reconstruction:
      1. Enforces path containment inside PRIVATE_STORAGE_ROOT when reading from disk.
      2. Blocks unauthorized downgrade from encrypted (is_encrypted=True) to plaintext.
      3. Verifies stored_sha256_hash (ciphertext digest) if recorded.
      4. Authenticates AES-GCM tag (supporting current & previous keys) BEFORE inspecting plaintext.
      5. Verifies plaintext SHA-256 against doc.sha256_hash (consistent across encrypted & legacy plaintext docs).
    """
    if stored_bytes is None:
        rel = (doc.stored_relative_path or "").strip()
        if not rel or rel.startswith("/") or ".." in Path(rel).parts:
            raise ValidationError(
                f"Relasi lampiran tidak aman untuk CaseDocument {doc.document_code}: '{rel}'."
            )
        root = (private_storage_root or Path(settings.PRIVATE_STORAGE_ROOT)).resolve()
        fpath = (root / rel).resolve()
        if not str(fpath).startswith(str(root) + os.sep) and fpath != root:
            raise ValidationError(
                f"Path lampiran keluar dari PRIVATE_STORAGE_ROOT untuk CaseDocument {doc.document_code}."
            )
        if not fpath.exists() or not fpath.is_file():
            raise ValidationError(
                f"Lampiran aktif hilang di storage untuk CaseDocument {doc.document_code}: {rel}"
            )
        raw_bytes = fpath.read_bytes()
    else:
        raw_bytes = stored_bytes

    actual_stored_sha = hashlib.sha256(raw_bytes).hexdigest()
    if doc.stored_sha256_hash and actual_stored_sha != doc.stored_sha256_hash:
        raise ValidationError(
            f"Checksum penyimpanan (ciphertext) tidak cocok untuk CaseDocument {doc.document_code}: "
            f"diharapkan {doc.stored_sha256_hash[:12]}..., ditemukan {actual_stored_sha[:12]}..."
        )

    # Anti-downgrade guard: encrypted documents MUST stay encrypted on disk
    allow_legacy = not bool(doc.is_encrypted)
    plain_bytes, was_encrypted, key_id = decrypt_document_bytes(
        raw_bytes,
        allow_legacy_plaintext=allow_legacy,
    )

    actual_plain_sha = hashlib.sha256(plain_bytes).hexdigest()
    if doc.sha256_hash and actual_plain_sha != doc.sha256_hash:
        raise ValidationError(
            f"Hash SHA-256 plaintext lampiran tidak cocok untuk CaseDocument {doc.document_code}: "
            f"diharapkan {doc.sha256_hash[:12]}..., ditemukan {actual_plain_sha[:12]}..."
        )

    return {
        "raw_bytes": raw_bytes,
        "plaintext_bytes": plain_bytes,
        "plaintext_sha256": actual_plain_sha,
        "stored_sha256": actual_stored_sha,
        "is_encrypted": was_encrypted,
        "encryption_key_id": key_id or "",
    }


def rotate_document_envelope(stored_bytes: bytes, *, expected_plaintext_sha256: str = "") -> tuple[bytes, str, str, str]:
    """
    Decrypt a stored document (legacy plaintext or previous-key SIJARA_DOC_V1) and re-encrypt under the active key.
    Returns (new_envelope_bytes, new_key_id, new_stored_sha256, plaintext_sha256).
    """
    plain_bytes, _, _ = decrypt_document_bytes(stored_bytes, allow_legacy_plaintext=True)
    plain_sha = hashlib.sha256(plain_bytes).hexdigest()
    if expected_plaintext_sha256 and plain_sha != expected_plaintext_sha256:
        raise ValidationError("Hash SHA-256 plaintext dokumen tidak cocok saat rotasi kunci.")
    new_env, new_key_id = encrypt_document_bytes(plain_bytes)
    return new_env, new_key_id, hashlib.sha256(new_env).hexdigest(), plain_sha


def _store_private_bytes(*, case: FollowUpCase, file_bytes: bytes, ext: str) -> tuple[str, Path, bytes, str]:
    root = Path(settings.PRIVATE_STORAGE_ROOT)
    rel_dir = Path("case_documents") / case.case_code
    abs_dir = root / rel_dir
    abs_dir.mkdir(parents=True, exist_ok=True)
    rel_path = rel_dir / f"{uuid.uuid4().hex}{ext}"
    abs_path = root / rel_path
    encrypted_bytes, key_id = encrypt_document_bytes(file_bytes)
    abs_path.write_bytes(encrypted_bytes)
    try:
        os.chmod(abs_path, 0o600)
    except OSError:
        pass
    return rel_path.as_posix(), abs_path, encrypted_bytes, key_id


def _assert_case_not_archived(case: FollowUpCase) -> None:
    if case.is_archived:
        raise ValidationError(
            f"Kasus {case.case_code} berstatus diarsipkan (read-only). "
            "Pulihkan arsip terlebih dahulu sebelum menambah catatan atau dokumen."
        )


@transaction.atomic
def create_follow_up_record(
    *,
    actor: User,
    case: FollowUpCase,
    activity_type: str,
    description: str,
    activity_date: datetime.date | None = None,
    outcome: str = "",
    next_action: str = "",
    next_follow_up_date: datetime.date | None = None,
    visibility: str = Visibility.HEALTHCARE_ONLY,
    school_summary: str = "",
) -> FollowUpRecord:
    if not actor or not actor.is_puskesmas_staff:
        raise PermissionDenied("Hanya staf Puskesmas yang dapat mencatat dokumentasi tindak lanjut.")
    case = FollowUpCase.objects.select_for_update().get(pk=case.pk)
    _assert_case_not_archived(case)
    if not (description or "").strip():
        raise ValidationError("Deskripsi kegiatan tindak lanjut wajib diisi.")

    act_date = activity_date or timezone.localdate()
    fu = FollowUpRecord.objects.create(
        case=case,
        activity_date=act_date,
        activity_type=activity_type,
        description=description.strip(),
        responsible_staff=actor,
        outcome=(outcome or "").strip(),
        next_action=(next_action or "").strip(),
        next_follow_up_date=next_follow_up_date,
        visibility=visibility,
        school_summary=(school_summary or "").strip(),
        created_by=actor,
    )

    update_fields = ["last_follow_up_date", "updated_by", "updated_at"]
    case.last_follow_up_date = act_date
    case.updated_by = actor
    if next_follow_up_date is not None:
        case.next_follow_up_date = next_follow_up_date
        update_fields.append("next_follow_up_date")
    case.save(update_fields=update_fields)

    record_audit(
        actor=actor,
        action="followup.recorded",
        object_type="FollowUpRecord",
        object_id=fu.id,
        summary=f"Mencatat tindak lanjut {fu.follow_up_code} ({fu.get_activity_type_display()}) pada {case.case_code}",
    )
    return fu


@transaction.atomic
def upload_case_document(
    *,
    actor: User,
    case: FollowUpCase,
    file_bytes: bytes,
    original_filename: str,
    description: str = "",
    related_follow_up: FollowUpRecord | None = None,
    related_referral: ReferralRecord | None = None,
    replaces_document: CaseDocument | None = None,
) -> CaseDocument:
    """Upload validated private attachment. Always defaults to HEALTHCARE_ONLY, encrypts at rest, and preserves previous versions."""
    if not actor or not actor.is_puskesmas_staff:
        raise PermissionDenied("Hanya staf Puskesmas yang dapat mengunggah dokumen kasus.")
    case = FollowUpCase.objects.select_for_update().get(pk=case.pk)
    _assert_case_not_archived(case)

    if replaces_document is not None and replaces_document.case_id != case.id:
        raise ValidationError("Dokumen yang digantikan tidak berasal dari kasus yang sama.")
    if related_follow_up is not None and related_follow_up.case_id != case.id:
        raise ValidationError("Catatan tindak lanjut yang ditautkan tidak berasal dari kasus yang sama.")
    if related_referral is not None and related_referral.case_id != case.id:
        raise ValidationError("Catatan rujukan yang ditautkan tidak berasal dari kasus yang sama.")

    ext, mime = validate_attachment_file(file_bytes=file_bytes, original_filename=original_filename)
    rel_path, abs_path, encrypted_bytes, key_id = _store_private_bytes(case=case, file_bytes=file_bytes, ext=ext)
    digest = hashlib.sha256(file_bytes).hexdigest()
    stored_digest = hashlib.sha256(encrypted_bytes).hexdigest()

    try:
        if replaces_document is not None:
            replaces_document.is_current = False
            replaces_document.save(update_fields=["is_current"])

        doc = CaseDocument.objects.create(
            case=case,
            related_follow_up=related_follow_up,
            related_referral=related_referral,
            original_filename=Path(original_filename).name[:255],
            stored_relative_path=rel_path,
            mime_type=mime,
            file_extension=ext,
            file_size=len(file_bytes),
            sha256_hash=digest,
            is_encrypted=True,
            encryption_key_id=key_id,
            stored_sha256_hash=stored_digest,
            description=(description or "").strip(),
            visibility=Visibility.HEALTHCARE_ONLY,
            is_sanitized_school_copy=False,
            replaces_document=replaces_document,
            is_current=True,
            uploaded_by=actor,
        )
        record_audit(
            actor=actor,
            action="document.replaced" if replaces_document else "document.uploaded",
            object_type="CaseDocument",
            object_id=doc.id,
            summary=f"Mengunggah lampiran privat {doc.document_code} ({doc.original_filename}) pada {case.case_code}",
        )
        return doc
    except Exception:
        abs_path.unlink(missing_ok=True)
        raise


@transaction.atomic
def create_authorized_school_copy(
    *,
    actor: User,
    case: FollowUpCase,
    reason: str,
    source_document: CaseDocument | None = None,
    sanitized_file_bytes: bytes | None = None,
    sanitized_filename: str = "",
    summary_text: str = "",
) -> CaseDocument:
    """
    Create a separate sanitized derivative approved for AUTHORIZED_SCHOOL_VIEW.
    Original confidential clinical documents NEVER become directly visible to teachers.
    Allowed only for ADMIN, PJ_KESWA, or the case's assigned NAKES.
    """
    if not actor or not actor.is_puskesmas_staff:
        raise PermissionDenied("Hanya staf Puskesmas berwenang yang dapat menerbitkan salinan untuk sekolah.")
    case = FollowUpCase.objects.select_for_update().get(pk=case.pk)
    _assert_case_not_archived(case)
    if actor.role == User.Role.NAKES and case.assigned_staff_id != actor.id:
        raise PermissionDenied(
            "Tenaga Kesehatan hanya dapat mengotorisasi salinan sekolah untuk kasus yang ditugaskan kepada dirinya."
        )
    if not (reason or "").strip():
        raise ValidationError("Alasan otorisasi visibilitas sekolah wajib diisi.")
    if source_document is not None and source_document.case_id != case.id:
        raise ValidationError("Dokumen sumber tidak berasal dari kasus yang sama.")

    if sanitized_file_bytes is not None:
        ext, mime = validate_attachment_file(
            file_bytes=sanitized_file_bytes,
            original_filename=sanitized_filename or "salinan_sekolah.pdf",
        )
        final_bytes = _strip_image_metadata(sanitized_file_bytes, ext) if ext in ALLOWED_IMAGE_EXTS else sanitized_file_bytes
        fname = Path(sanitized_filename or f"arahan_sekolah_{case.case_code}{ext}").name
    else:
        final_bytes = _generate_sanitized_school_pdf(
            case=case,
            summary_text=summary_text or "Perlu evaluasi / tindak lanjut Puskesmas.",
            author_name=actor.full_name,
        )
        ext, mime = validate_attachment_file(file_bytes=final_bytes, original_filename="arahan_sekolah.pdf")
        fname = f"arahan_sekolah_{case.case_code}.pdf"

    rel_path, abs_path, encrypted_bytes, key_id = _store_private_bytes(case=case, file_bytes=final_bytes, ext=ext)
    digest = hashlib.sha256(final_bytes).hexdigest()
    stored_digest = hashlib.sha256(encrypted_bytes).hexdigest()

    try:
        doc = CaseDocument.objects.create(
            case=case,
            source_document=source_document,
            original_filename=fname[:255],
            stored_relative_path=rel_path,
            mime_type=mime,
            file_extension=ext,
            file_size=len(final_bytes),
            sha256_hash=digest,
            is_encrypted=True,
            encryption_key_id=key_id,
            stored_sha256_hash=stored_digest,
            description=(summary_text or f"Salinan tersanitasi untuk koordinasi {case.school.name}").strip()[:255],
            visibility=Visibility.AUTHORIZED_SCHOOL_VIEW,
            is_sanitized_school_copy=True,
            is_current=True,
            visibility_authorized_by=actor,
            visibility_authorized_at=timezone.now(),
            visibility_reason=reason.strip()[:255],
            uploaded_by=actor,
        )
        record_audit(
            actor=actor,
            action="document.school_copy_authorized",
            object_type="CaseDocument",
            object_id=doc.id,
            summary=f"Menerbitkan salinan sekolah tersanitasi {doc.document_code} untuk {case.case_code} ({case.school.name})",
        )
        return doc
    except Exception:
        abs_path.unlink(missing_ok=True)
        raise


def can_access_document(*, user: User, doc: CaseDocument) -> bool:
    """Enforce backend authorization for private file downloads (prevents IDOR & teacher leakage)."""
    if not user or not getattr(user, "is_authenticated", False) or not user.is_approved:
        return False
    if user.is_puskesmas_staff:
        return True
    if user.is_guru_role:
        if not (
            doc.visibility == Visibility.AUTHORIZED_SCHOOL_VIEW
            and doc.is_sanitized_school_copy
            and doc.is_current
        ):
            return False
        if doc.case.school_id not in set(authorized_school_ids(user)):
            return False
        from apps.screening.selectors import authorized_teacher_case_ids

        return doc.case_id in authorized_teacher_case_ids(user)
    return False


def read_private_document_bytes(*, user: User, doc: CaseDocument) -> bytes:
    if not can_access_document(user=user, doc=doc):
        raise PermissionDenied("Anda tidak memiliki izin mengunduh dokumen ini.")
    # Validate path traversal guard first, then run centralized AES-GCM + anti-downgrade + SHA-256 verification
    resolve_safe_private_path(doc.stored_relative_path)
    verified = verify_stored_case_document(doc)
    plain_bytes = verified["plaintext_bytes"]
    record_audit(
        actor=user,
        action="document.downloaded",
        object_type="CaseDocument",
        object_id=doc.id,
        summary=f"Mengunduh dokumen privat {doc.document_code} ({doc.original_filename}) pada {doc.case.case_code}",
        metadata={"visibility": doc.visibility, "is_sanitized_school_copy": doc.is_sanitized_school_copy},
    )
    return plain_bytes
