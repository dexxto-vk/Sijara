"""Views for Import Center, Column Mapping, Preview/Validation, HTMX Job Progress, Batch History, and Controlled Rollback."""
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from apps.accounts.models import User
from apps.accounts.permissions import require_roles
from apps.imports.models import ImportBatch, ImportMappingTemplate, ImportRow
from apps.imports.services import (
    COLUMN_SYNONYMS,
    SchoolLookup,
    build_error_rows_csv,
    cancel_import_batch,
    commit_import_batch,
    enqueue_async_staging_job,
    enqueue_import_commit_job,
    resolve_review_row,
    resolve_school_by_name,
    rollback_import_batch,
    stage_import_batch,
    update_batch_mapping,
)
from apps.lifecycle.services import record_audit
from apps.participants.models import ReportingPeriod
from apps.schools.models import School, SchoolAlias, normalize_school_name


@require_roles(User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
def import_center(request):
    if request.method == "POST":
        uploaded = request.FILES.get("import_file")
        dataset_type = request.POST.get("dataset_type", ImportBatch.DatasetType.PARTICIPANTS)
        instrument_code = request.POST.get("instrument_code", "MMYS_10_18")
        period_id = request.POST.get("period_id") or None
        raw_hh = request.POST.get("has_header", "auto")
        has_header = True if raw_hh == "yes" else (False if raw_hh == "no" else "auto")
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
            raw_bytes = uploaded.read()
            async_bytes_threshold = int(getattr(settings, "IMPORT_ASYNC_STAGING_BYTES", 1024 * 1024))
            if len(raw_bytes) > async_bytes_threshold:
                batch, _ = enqueue_async_staging_job(
                    actor=request.user,
                    file_bytes=raw_bytes,
                    file_name=uploaded.name,
                    dataset_type=dataset_type,
                    instrument_code=instrument_code,
                    period=period,
                    sheet_name=sheet_name,
                    has_header=has_header,
                    header_row=header_row,
                    column_map=col_map,
                )
                messages.info(
                    request,
                    f"Berkas besar ({batch.batch_code}) dijadwalkan untuk staging di latar belakang. Halaman akan diperbarui otomatis.",
                )
                return redirect("imports:detail", batch_id=batch.id)
            batch = stage_import_batch(
                actor=request.user,
                file_bytes=raw_bytes,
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
            elif action == "quick_add_school":
                if batch.status in {ImportBatch.Status.COMMITTED, ImportBatch.Status.ROLLED_BACK, ImportBatch.Status.CANCELLED}:
                    raise ValidationError("Batch sudah selesai dan tidak dapat divalidasi ulang.")
                school_name = (request.POST.get("school_name") or "").strip()
                if not school_name:
                    raise ValidationError("Nama sekolah wajib diisi.")
                level = request.POST.get("level") or School.Level.LAINNYA
                npsn = (request.POST.get("npsn") or "").strip()
                with transaction.atomic():
                    existing = resolve_school_by_name(school_name, npsn or None)
                    if existing is None:
                        school = School.objects.create(name=school_name, level=level, npsn=npsn)
                        record_audit(
                            actor=request.user,
                            action="school.created",
                            object_type="School",
                            object_id=school.id,
                            summary=f"Menambahkan sekolah {school.name} dari pratinjau impor {batch.batch_code}",
                        )
                    update_batch_mapping(actor=request.user, batch=batch, column_map=batch.column_map or {})
                messages.success(request, f"Sekolah '{school_name}' didaftarkan dan batch divalidasi ulang.")
            elif action == "quick_add_alias":
                if batch.status in {ImportBatch.Status.COMMITTED, ImportBatch.Status.ROLLED_BACK, ImportBatch.Status.CANCELLED}:
                    raise ValidationError("Batch sudah selesai dan tidak dapat divalidasi ulang.")
                alias_name = (request.POST.get("alias_name") or "").strip()
                target_school = get_object_or_404(School, id=request.POST.get("school_id"))
                if not alias_name:
                    raise ValidationError("Nama alias sekolah wajib diisi.")
                with transaction.atomic():
                    alias, created = SchoolAlias.objects.get_or_create(
                        normalized_alias=normalize_school_name(alias_name),
                        defaults={"school": target_school, "alias_name": alias_name},
                    )
                    if created:
                        record_audit(
                            actor=request.user,
                            action="school.alias_created",
                            object_type="SchoolAlias",
                            object_id=alias.id,
                            summary=f"Menambahkan alias '{alias_name}' -> {target_school.name} dari impor {batch.batch_code}",
                        )
                    update_batch_mapping(actor=request.user, batch=batch, column_map=batch.column_map or {})
                messages.success(request, f"Alias '{alias_name}' ditautkan ke {target_school.name} dan batch divalidasi ulang.")
            elif action == "commit":
                override_dup = request.POST.get("override_duplicate") == "yes"
                override_reason = request.POST.get("override_reason", "")
                async_threshold = int(getattr(settings, "IMPORT_ASYNC_ROW_THRESHOLD", 500) or 500)
                if batch.total_rows > async_threshold:
                    enqueue_import_commit_job(
                        actor=request.user,
                        batch=batch,
                        override_duplicate=override_dup,
                        override_reason=override_reason,
                    )
                    messages.info(
                        request,
                        f"Batch {batch.batch_code} ({batch.total_rows} baris) dimasukkan ke antrean latar belakang. Progres diperbarui otomatis.",
                    )
                else:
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

    unregistered_map = {}
    if batch.status not in {
        ImportBatch.Status.PROCESSING,
        ImportBatch.Status.COMMITTED,
        ImportBatch.Status.ROLLED_BACK,
        ImportBatch.Status.CANCELLED,
    }:
        school_lookup = SchoolLookup()
        for r in batch.rows.filter(state=ImportRow.State.ERROR):
            raw_sch = (r.normalized_data.get("school_name") or "").strip()
            raw_npsn = (r.normalized_data.get("npsn") or "").strip()
            if raw_sch and school_lookup.resolve(raw_sch, raw_npsn or None) is None:
                norm_key = normalize_school_name(raw_sch)
                if norm_key and norm_key not in unregistered_map:
                    unregistered_map[norm_key] = raw_sch

    rows = batch.rows.select_related("candidate_participant", "created_participant", "created_screening")[:100]
    latest_job = batch.jobs.first()
    return render(
        request,
        "imports/detail.html",
        {
            "batch": batch,
            "latest_job": latest_job,
            "rows": rows,
            "unregistered_schools": list(unregistered_map.values()),
            "existing_schools": School.objects.order_by("name"),
            "school_levels": School.Level.choices,
            "active_nav": "imports",
        },
    )


@require_roles(User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
def import_job_status(request, batch_id):
    """HTMX partial endpoint polling DB-backed ImportJob progress until batch finishes."""
    batch = get_object_or_404(ImportBatch, id=batch_id)
    latest_job = batch.jobs.first()
    resp = render(
        request,
        "imports/partials/job_status.html",
        {"batch": batch, "latest_job": latest_job},
    )
    if batch.status != ImportBatch.Status.PROCESSING and request.headers.get("HX-Request") == "true":
        resp["HX-Refresh"] = "true"
    return resp


@require_roles(User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
def export_error_rows(request, batch_id):
    batch = get_object_or_404(ImportBatch, id=batch_id)
    csv_body = build_error_rows_csv(batch)
    resp = HttpResponse("\ufeff" + csv_body, content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="{batch.batch_code}_baris_gagal.csv"'
    return resp
