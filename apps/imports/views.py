"""Views for Import Center: upload, staging preview, NEEDS_REVIEW reconciliation, commit, rollback, and error CSV export."""
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from apps.accounts.models import User
from apps.accounts.permissions import require_roles
from apps.imports.models import ImportBatch, ImportRow
from apps.imports.services import (
    build_error_rows_csv,
    commit_import_batch,
    resolve_review_row,
    rollback_import_batch,
    stage_import_batch,
)


@require_roles(User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
def import_center(request):
    if request.method == "POST":
        uploaded = request.FILES.get("import_file")
        has_header = request.POST.get("has_header") == "yes"
        header_row = int(request.POST.get("header_row") or 1)
        sheet_name = (request.POST.get("sheet_name") or "").strip()
        if not uploaded:
            messages.error(request, "Pilih berkas .xlsx atau .csv terlebih dulu.")
            return redirect("imports:center")
        try:
            batch = stage_import_batch(
                actor=request.user,
                file_bytes=uploaded.read(),
                file_name=uploaded.name,
                sheet_name=sheet_name,
                has_header=has_header,
                header_row=header_row,
            )
            messages.success(request, f"Batch {batch.batch_code} berhasil divalidasi.")
            return redirect("imports:detail", batch_id=batch.id)
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
            return redirect("imports:center")

    batches = ImportBatch.objects.select_related("uploaded_by")[:30]
    return render(request, "imports/center.html", {"batches": batches, "active_nav": "imports"})


@require_roles(User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
def import_detail(request, batch_id):
    batch = get_object_or_404(ImportBatch, id=batch_id)
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "resolve_row":
                row = get_object_or_404(ImportRow, id=request.POST.get("row_id"), batch=batch)
                resolve_review_row(actor=request.user, row=row, decision=request.POST.get("decision"))
                messages.info(request, f"Baris #{row.row_number} diperbarui.")
            elif action == "commit":
                count = commit_import_batch(actor=request.user, batch=batch)
                messages.success(request, f"Batch {batch.batch_code} tersimpan ({count} peserta baru).")
            elif action == "rollback":
                reverted = rollback_import_batch(actor=request.user, batch=batch)
                messages.warning(request, f"Batch {batch.batch_code} di-rollback ({reverted} peserta dibatalkan).")
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
        return redirect("imports:detail", batch_id=batch.id)

    rows = batch.rows.select_related("candidate_participant", "created_participant")[:100]
    return render(request, "imports/detail.html", {"batch": batch, "rows": rows, "active_nav": "imports"})


@require_roles(User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
def export_error_rows(request, batch_id):
    batch = get_object_or_404(ImportBatch, id=batch_id)
    csv_body = build_error_rows_csv(batch)
    resp = HttpResponse("\ufeff" + csv_body, content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="{batch.batch_code}_baris_gagal.csv"'
    return resp
