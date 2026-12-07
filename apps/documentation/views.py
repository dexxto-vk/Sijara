"""Views for Follow-up Documentation, Private Document Management, Sanitized School Copies, and Authorized Downloads."""
import io

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render

from apps.accounts.models import User
from apps.accounts.permissions import require_roles
from apps.cases.models import FollowUpCase
from apps.documentation.models import CaseDocument, FollowUpRecord, Visibility
from apps.documentation.services import (
    create_authorized_school_copy,
    create_follow_up_record,
    read_private_document_bytes,
    upload_case_document,
)
from apps.participants.normalizers import parse_flexible_date

STAFF_ROLES = (User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)


@require_roles(*STAFF_ROLES)
def case_followups_view(request, case_id):
    case = get_object_or_404(FollowUpCase.objects.select_related("participant", "school"), id=case_id)
    if request.method == "POST":
        try:
            act_date, _ = parse_flexible_date(request.POST.get("activity_date"))
            next_date, _ = parse_flexible_date(request.POST.get("next_follow_up_date"))
            fu = create_follow_up_record(
                actor=request.user,
                case=case,
                activity_date=act_date,
                activity_type=request.POST.get("activity_type") or FollowUpRecord.ActivityType.INITIAL_REVIEW,
                description=request.POST.get("description", ""),
                outcome=request.POST.get("outcome", ""),
                next_action=request.POST.get("next_action", ""),
                next_follow_up_date=next_date,
                visibility=request.POST.get("visibility") or Visibility.HEALTHCARE_ONLY,
                school_summary=request.POST.get("school_summary", ""),
            )
            messages.success(request, f"Dokumentasi tindak lanjut {fu.follow_up_code} berhasil dicatat.")
        except (ValidationError, PermissionDenied) as exc:
            msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            messages.error(request, msg)
        return redirect("documentation:case_followups", case_id=case.id)

    follow_ups = case.follow_ups.select_related("responsible_staff").all()
    return render(
        request,
        "documentation/followups.html",
        {
            "case": case,
            "follow_ups": follow_ups,
            "activity_choices": FollowUpRecord.ActivityType.choices,
            "visibility_choices": Visibility.choices,
            "active_nav": "cases_list",
        },
    )


@require_roles(*STAFF_ROLES)
def document_management_view(request):
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            case = get_object_or_404(FollowUpCase, id=request.POST.get("case_id"))
            if action == "upload_document":
                uploaded = request.FILES.get("attachment")
                if not uploaded:
                    raise ValidationError("Pilih berkas gambar (JPG/PNG/WEBP) atau PDF untuk diunggah.")
                replaces_id = request.POST.get("replaces_document_id") or None
                replaces_doc = get_object_or_404(CaseDocument, id=replaces_id) if replaces_id else None
                fu_id = request.POST.get("related_follow_up_id") or None
                fu = get_object_or_404(FollowUpRecord, id=fu_id) if fu_id else None
                doc = upload_case_document(
                    actor=request.user,
                    case=case,
                    file_bytes=uploaded.read(),
                    original_filename=uploaded.name,
                    description=request.POST.get("description", ""),
                    related_follow_up=fu,
                    replaces_document=replaces_doc,
                )
                messages.success(request, f"Dokumen privat {doc.document_code} diunggah (Khusus Tenaga Kesehatan).")
            elif action == "authorize_school_copy":
                src_id = request.POST.get("source_document_id") or None
                src_doc = get_object_or_404(CaseDocument, id=src_id) if src_id else None
                uploaded_copy = request.FILES.get("sanitized_file")
                doc = create_authorized_school_copy(
                    actor=request.user,
                    case=case,
                    reason=request.POST.get("reason", ""),
                    source_document=src_doc,
                    sanitized_file_bytes=uploaded_copy.read() if uploaded_copy else None,
                    sanitized_filename=uploaded_copy.name if uploaded_copy else "",
                    summary_text=request.POST.get("summary_text", ""),
                )
                messages.success(
                    request,
                    f"Salinan tersanitasi {doc.document_code} diterbitkan untuk koordinasi {case.school.name}.",
                )
        except (ValidationError, PermissionDenied) as exc:
            msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            messages.error(request, msg)
        return redirect("documentation:list")

    case_filter = request.GET.get("case", "")
    vis_filter = request.GET.get("visibility", "")
    docs = CaseDocument.objects.select_related(
        "case", "case__participant", "case__school", "uploaded_by", "visibility_authorized_by"
    ).all()
    if case_filter:
        docs = docs.filter(case_id=case_filter)
    if vis_filter:
        docs = docs.filter(visibility=vis_filter)

    page_obj = Paginator(docs, 25).get_page(request.GET.get("page"))
    return render(
        request,
        "documentation/documents.html",
        {
            "page_obj": page_obj,
            "cases": FollowUpCase.objects.select_related("participant", "school").all()[:100],
            "visibility_choices": Visibility.choices,
            "selected_case": case_filter,
            "selected_visibility": vis_filter,
            "active_nav": "documents",
        },
    )


@login_required
def download_document_view(request, doc_id):
    """Authorization-controlled private document download endpoint (prevents IDOR & unauthorized teacher downloads)."""
    doc = get_object_or_404(CaseDocument.objects.select_related("case", "case__school"), id=doc_id)
    payload = read_private_document_bytes(user=request.user, doc=doc)
    resp = FileResponse(
        io.BytesIO(payload),
        as_attachment=True,
        filename=doc.original_filename,
        content_type=doc.mime_type,
    )
    resp["X-Content-Type-Options"] = "nosniff"
    return resp
