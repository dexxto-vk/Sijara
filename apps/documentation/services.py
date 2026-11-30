"""Follow-up documentation services, strict private file validation (Pillow + pypdf), and separate sanitized school copies."""
import datetime
import hashlib
import io
import uuid
from pathlib import Path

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
from apps.documentation.models import CaseDocument, FollowUpRecord, Visibility
from apps.schools.selectors import authorized_school_ids

MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_PDF_BYTES = 10 * 1024 * 1024   # 10 MB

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
                img.verify()
            with Image.open(io.BytesIO(file_bytes)) as img2:
                img2.load()
                fmt = (img2.format or "").upper()
        except (UnidentifiedImageError, OSError, SyntaxError) as exc:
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


def _store_private_bytes(*, case: FollowUpCase, file_bytes: bytes, ext: str) -> str:
    root = Path(settings.PRIVATE_STORAGE_ROOT)
    rel_dir = Path("case_documents") / case.case_code
    abs_dir = root / rel_dir
    abs_dir.mkdir(parents=True, exist_ok=True)
    rel_path = rel_dir / f"{uuid.uuid4().hex}{ext}"
    (root / rel_path).write_bytes(file_bytes)
    return rel_path.as_posix()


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
    """Upload validated private attachment. Always defaults to HEALTHCARE_ONLY and preserves previous versions."""
    if not actor or not actor.is_puskesmas_staff:
        raise PermissionDenied("Hanya staf Puskesmas yang dapat mengunggah dokumen kasus.")

    ext, mime = validate_attachment_file(file_bytes=file_bytes, original_filename=original_filename)
    rel_path = _store_private_bytes(case=case, file_bytes=file_bytes, ext=ext)
    digest = hashlib.sha256(file_bytes).hexdigest()

    if replaces_document is not None:
        if replaces_document.case_id != case.id:
            raise ValidationError("Dokumen yang digantikan tidak berasal dari kasus yang sama.")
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
    if actor.role == User.Role.NAKES and case.assigned_staff_id != actor.id:
        raise PermissionDenied(
            "Tenaga Kesehatan hanya dapat mengotorisasi salinan sekolah untuk kasus yang ditugaskan kepada dirinya."
        )
    if not (reason or "").strip():
        raise ValidationError("Alasan otorisasi visibilitas sekolah wajib diisi.")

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

    rel_path = _store_private_bytes(case=case, file_bytes=final_bytes, ext=ext)
    digest = hashlib.sha256(final_bytes).hexdigest()

    doc = CaseDocument.objects.create(
        case=case,
        source_document=source_document,
        original_filename=fname[:255],
        stored_relative_path=rel_path,
        mime_type=mime,
        file_extension=ext,
        file_size=len(final_bytes),
        sha256_hash=digest,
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


def can_access_document(*, user: User, doc: CaseDocument) -> bool:
    """Enforce backend authorization for private file downloads (prevents IDOR & teacher leakage)."""
    if not user or not getattr(user, "is_authenticated", False) or not user.is_approved:
        return False
    if user.is_puskesmas_staff:
        return True
    if user.is_guru_role:
        return (
            doc.visibility == Visibility.AUTHORIZED_SCHOOL_VIEW
            and doc.is_sanitized_school_copy
            and doc.is_current
            and doc.case.school_id in set(authorized_school_ids(user))
        )
    return False


def read_private_document_bytes(*, user: User, doc: CaseDocument) -> bytes:
    if not can_access_document(user=user, doc=doc):
        raise PermissionDenied("Anda tidak memiliki izin mengunduh dokumen ini.")
    root = Path(settings.PRIVATE_STORAGE_ROOT).resolve()
    target = (root / doc.stored_relative_path).resolve()
    if not str(target).startswith(str(root)) or not target.exists():
        raise ValidationError("Berkas dokumen tidak ditemukan di penyimpanan privat.")
    return target.read_bytes()
