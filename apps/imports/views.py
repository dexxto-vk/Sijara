"""Views for Import Center, Column Mapping, Preview/Validation, Batch History, and Controlled Rollback."""
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from apps.accounts.models import User
from apps.accounts.permissions import require_roles
from apps.imports.models import ImportBatch, ImportMappingTemplate, ImportRow
from apps.imports.services import (
    COLUMN_SYNONYMS,
    build_error_rows_csv,
    cancel_import_batch,
    commit_import_batch,
    resolve_review_row,
    rollback_import_batch,
    stage_import_batch,
    update_batch_mapping,
)
from apps.participants.models import ReportingPeriod


@require_roles(User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
def import_center(request):
    if request.method == "POST":
        uploaded = request.FILES.get("import_file")
        dataset_type = request.POST.get("dataset_type", ImportBatch.DatasetType.PARTICIPANTS)
        instrument_code = request.POST.get("instrument_code", "MMYS_10_18")
        period_id = request.POST.get("period_id") or None
        has_header = request.POST.get("has_header") == "yes"
        header_row = int(request.POST.get("header_row") or 1)
        sheet_name = (request.POST.get("sheet_name") or "").strip()
        template_id = request.POST.get("template_id") or None

        if not uploaded:
            messages.error(request, "Pilih berkas .xlsx atau .csv terlebih dulu.")
            return redirect("imports:center")

        period = ReportingPeriod.objects.filter(id=period_id).first() if period_id else None
        col_map = None
        if template_id:
            tpl = ImportMappingTemplate.objects.filter(id=template_id).first()
            if tpl:
                col_map = tpl.column_map
                has_header = tpl.has_header
                header_row = tpl.header_row

        try:
            batch = stage_import_batch(
                actor=request.user,
                file_bytes=uploaded.read(),
                file_name=uploaded.name,
                dataset_type=dataset_type,
                instrument_code=instrument_code,
                period=period,
                sheet_name=sheet_name,
                has_header=has_header,
                header_row=header_row,
                column_map=col_map,
            )
            messages.success(request, f"Batch {batch.batch_code} berhasil diunggah. Periksa pemetaan kolom sebelum simpan.")
            return redirect("imports:mapping", batch_id=batch.id)
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
            return redirect("imports:center")

    batches = ImportBatch.objects.select_related("uploaded_by", "period")[:30]
    periods = ReportingPeriod.objects.all()
    templates = ImportMappingTemplate.objects.all()
    return render(
        request,
        "imports/center.html",
        {
            "batches": batches,
            "periods": periods,
            "templates": templates,
            "dataset_choices": ImportBatch.DatasetType.choices,
            "active_nav": "imports",
        },
    )


@require_roles(User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
def import_mapping(request, batch_id):
    batch = get_object_or_404(ImportBatch, id=batch_id)
    target_fields = list(COLUMN_SYNONYMS.keys())

    if request.method == "POST":
        new_map = {}
        for field in target_fields:
            chosen = (request.POST.get(f"map_{field}") or "").strip()
            if chosen:
                new_map[field] = chosen
        tpl_name = (request.POST.get("template_name") or "").strip()
        try:
            update_batch_mapping(actor=request.user, batch=batch, column_map=new_map, template_name=tpl_name)
            messages.success(request, "Pemetaan kolom diperbarui.")
            return redirect("imports:detail", batch_id=batch.id)
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))

    mapping_rows = [
        {
            "field": f,
            "mapped_to": batch.column_map.get(f, ""),
            "confidence": batch.mapping_confidence.get(f, 0),
        }
        for f in target_fields
    ]
    return render(
        request,
        "imports/mapping.html",
        {
            "batch": batch,
            "mapping_rows": mapping_rows,
            "active_nav": "imports",
        },
    )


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
                override_dup = request.POST.get("override_duplicate") == "yes"
                override_reason = request.POST.get("override_reason", "")
                count = commit_import_batch(
                    actor=request.user,
                    batch=batch,
                    override_duplicate=override_dup,
                    override_reason=override_reason,
                )
                messages.success(request, f"Batch {batch.batch_code} tersimpan ({count} entitas).")
            elif action == "cancel":
                cancel_import_batch(actor=request.user, batch=batch)
                messages.info(request, f"Batch {batch.batch_code} dibatalkan.")
            elif action == "rollback":
                reason = request.POST.get("rollback_reason", "")
                reverted = rollback_import_batch(actor=request.user, batch=batch, reason=reason)
                messages.warning(request, f"Batch {batch.batch_code} di-rollback ({reverted} record dibatalkan).")
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
        return redirect("imports:detail", batch_id=batch.id)

    rows = batch.rows.select_related("candidate_participant", "created_participant", "created_screening")[:100]
    return render(request, "imports/detail.html", {"batch": batch, "rows": rows, "active_nav": "imports"})


@require_roles(User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
def export_error_rows(request, batch_id):
    batch = get_object_or_404(ImportBatch, id=batch_id)
    csv_body = build_error_rows_csv(batch)
    resp = HttpResponse("\ufeff" + csv_body, content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="{batch.batch_code}_baris_gagal.csv"'
    return resp
