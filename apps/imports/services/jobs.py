"""DB-backed background job queue service for large ImportBatch commits (no external broker required)."""
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.utils import timezone

from apps.audit.services import record_audit
from apps.imports.models import ImportBatch, ImportJob, ImportRow
from apps.imports.services.committers import commit_import_batch


@transaction.atomic
def enqueue_import_commit_job(
    *,
    actor,
    batch: ImportBatch,
    override_duplicate: bool = False,
    override_reason: str = "",
) -> ImportJob:
    """Validate batch preconditions and enqueue an ImportJob for the DB-backed worker."""
    locked_batch = ImportBatch.objects.select_for_update().get(pk=batch.pk)
    if locked_batch.status != ImportBatch.Status.VALIDATED:
        raise ValidationError("Hanya batch berstatus Tervalidasi yang dapat dimasukkan ke antrean simpan.")

    unresolved = locked_batch.rows.filter(
        state=ImportRow.State.NEEDS_REVIEW, review_decision=ImportRow.ReviewDecision.PENDING
    ).count()
    if unresolved > 0:
        raise ValidationError(f"Masih ada {unresolved} baris NEEDS_REVIEW yang belum diputuskan.")

    if locked_batch.duplicate_of_batch_code:
        if not override_duplicate or not (override_reason or "").strip():
            raise ValidationError(
                f"Berkas identik sudah tersimpan pada {locked_batch.duplicate_of_batch_code}. "
                "Centang konfirmasi override dan isi alasan jika memang perlu impor ulang."
            )

    locked_batch.status = ImportBatch.Status.PROCESSING
    locked_batch.save(update_fields=["status"])

    job = ImportJob.objects.create(
        batch=locked_batch,
        job_type=ImportJob.JobType.COMMIT,
        status=ImportJob.Status.QUEUED,
        requested_by=actor if getattr(actor, "is_authenticated", False) else None,
        override_duplicate=bool(override_duplicate),
        override_reason=(override_reason or "").strip(),
        total_rows=locked_batch.total_rows,
        processed_rows=0,
    )
    record_audit(
        actor=actor,
        action="import.job_queued",
        object_type="ImportJob",
        object_id=job.id,
        summary=f"Menjadwalkan proses latar belakang untuk {locked_batch.batch_code} ({locked_batch.total_rows} baris)",
    )
    return job


def _claim_next_queued_job() -> ImportJob | None:
    """Atomically claim one QUEUED ImportJob using SKIP LOCKED where supported (PostgreSQL)."""
    with transaction.atomic():
        qs = ImportJob.objects.filter(status=ImportJob.Status.QUEUED).order_by("created_at")
        if connection.features.has_select_for_update_skip_locked:
            qs = qs.select_for_update(skip_locked=True)
        else:
            qs = qs.select_for_update()
        # Lock ImportJob table alone (no nullable LEFT OUTER JOIN in FOR UPDATE on PostgreSQL)
        job = qs.first()
        if job is None:
            return None
        job.status = ImportJob.Status.RUNNING
        job.started_at = timezone.now()
        job.save(update_fields=["status", "started_at", "updated_at"])
        return ImportJob.objects.select_related("batch", "requested_by").get(pk=job.pk)


def process_import_job(job: ImportJob) -> ImportJob:
    """Execute a claimed/queued ImportJob cleanly, updating progress and restoring batch state on error."""
    if job.status == ImportJob.Status.QUEUED:
        ImportJob.objects.filter(pk=job.pk, status=ImportJob.Status.QUEUED).update(
            status=ImportJob.Status.RUNNING,
            started_at=timezone.now(),
        )
        job.refresh_from_db()

    def _on_progress(done: int, total: int) -> None:
        ImportJob.objects.filter(pk=job.pk).update(
            processed_rows=done,
            total_rows=total,
            updated_at=timezone.now(),
        )

    try:
        created_count = commit_import_batch(
            actor=job.requested_by,
            batch=job.batch,
            override_duplicate=job.override_duplicate,
            override_reason=job.override_reason,
            allow_processing_status=True,
            progress_callback=_on_progress,
        )
        job.status = ImportJob.Status.COMPLETED
        job.processed_rows = job.batch.total_rows
        job.created_count = created_count
        job.finished_at = timezone.now()
        job.error_message = ""
        job.save(
            update_fields=[
                "status",
                "processed_rows",
                "created_count",
                "finished_at",
                "error_message",
                "updated_at",
            ]
        )
    except Exception as exc:
        msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
        job.status = ImportJob.Status.FAILED
        job.error_message = msg[:1000]
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "error_message", "finished_at", "updated_at"])
        # Restore batch to VALIDATED so staff can inspect the failure and retry cleanly
        ImportBatch.objects.filter(pk=job.batch_id, status=ImportBatch.Status.PROCESSING).update(
            status=ImportBatch.Status.VALIDATED
        )
    return job


def process_next_import_job() -> ImportJob | None:
    """Claim and process one queued ImportJob; returns the processed job or None if queue is empty."""
    job = _claim_next_queued_job()
    if job is None:
        return None
    return process_import_job(job)
