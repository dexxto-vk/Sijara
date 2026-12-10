"""DB-backed background job queue with leases, heartbeats, fencing tokens, stale-job recovery, and async large-file staging."""
from __future__ import annotations

import datetime
import hashlib
import os
import socket
import uuid
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.utils import timezone

from apps.audit.services import record_audit
from apps.documentation.services import decrypt_document_bytes, encrypt_document_bytes
from apps.imports.models import ImportBatch, ImportJob, ImportRow
from apps.imports.services.committers import commit_import_batch
from apps.imports.services.staging import stage_into_existing_batch

DEFAULT_LEASE_SECONDS = 300
DEFAULT_MAX_ATTEMPTS = 3


def default_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"[:80]


@transaction.atomic
def enqueue_import_commit_job(
    *,
    actor,
    batch: ImportBatch,
    override_duplicate: bool = False,
    override_reason: str = "",
) -> ImportJob:
    """Validate batch preconditions and enqueue an ImportJob for the DB-backed worker (idempotent against duplicate enqueue)."""
    locked_batch = ImportBatch.objects.select_for_update().get(pk=batch.pk)
    if locked_batch.status != ImportBatch.Status.VALIDATED:
        raise ValidationError("Hanya batch berstatus Tervalidasi yang dapat dimasukkan ke antrean simpan.")

    if ImportJob.objects.filter(
        batch=locked_batch,
        job_type=ImportJob.JobType.COMMIT,
        status__in=[ImportJob.Status.QUEUED, ImportJob.Status.RUNNING],
    ).exists():
        raise ValidationError(f"Batch {locked_batch.batch_code} sudah memiliki pekerjaan aktif di antrean.")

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
        max_attempts=DEFAULT_MAX_ATTEMPTS,
    )
    record_audit(
        actor=actor,
        action="import.job_queued",
        object_type="ImportJob",
        object_id=job.id,
        summary=f"Menjadwalkan proses latar belakang untuk {locked_batch.batch_code} ({locked_batch.total_rows} baris)",
    )
    return job


@transaction.atomic
def enqueue_async_staging_job(
    *,
    actor,
    file_bytes: bytes,
    file_name: str,
    dataset_type: str = ImportBatch.DatasetType.PARTICIPANTS,
    instrument_code: str = "MMYS_10_18",
    period=None,
    sheet_name: str = "",
    has_header: bool | str = "auto",
    header_row: int = 1,
    column_map: dict[str, str] | None = None,
) -> tuple[ImportBatch, ImportJob]:
    """
    Encrypt and store a large uploaded spreadsheet temporarily inside PRIVATE_STORAGE_ROOT/import_uploads/,
    create a STAGING_QUEUED ImportBatch + STAGE ImportJob, and let the background worker run staging
    without hitting Gunicorn HTTP timeouts.
    """
    file_hash = hashlib.sha256(file_bytes).hexdigest()
    batch = ImportBatch.objects.create(
        dataset_type=dataset_type,
        instrument_code=instrument_code,
        period=period,
        file_name=Path(file_name).name[:255],
        file_hash=file_hash,
        sheet_name=sheet_name,
        has_header=True if has_header == "auto" else bool(has_header),
        header_row=header_row,
        column_map=column_map or {},
        status=ImportBatch.Status.STAGING_QUEUED,
        uploaded_by=actor if getattr(actor, "is_authenticated", False) else None,
    )

    rel_path = f"import_uploads/{batch.batch_code}_{uuid.uuid4().hex}.enc"
    root = Path(settings.PRIVATE_STORAGE_ROOT)
    abs_path = (root / rel_path).resolve()
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    enc_bytes, _ = encrypt_document_bytes(file_bytes)
    abs_path.write_bytes(enc_bytes)
    try:
        os.chmod(abs_path, 0o600)
    except OSError:
        pass

    job = ImportJob.objects.create(
        batch=batch,
        job_type=ImportJob.JobType.STAGE,
        status=ImportJob.Status.QUEUED,
        requested_by=actor if getattr(actor, "is_authenticated", False) else None,
        staging_file_path=rel_path,
        staging_options={
            "sheet_name": sheet_name,
            "has_header": has_header,
            "header_row": header_row,
            "column_map": column_map,
        },
        max_attempts=DEFAULT_MAX_ATTEMPTS,
    )
    record_audit(
        actor=actor,
        action="import.staging_job_queued",
        object_type="ImportJob",
        object_id=job.id,
        summary=f"Menjadwalkan staging asinkron berkas besar {batch.batch_code} ({batch.file_name})",
    )
    return batch, job


def reclaim_stale_import_jobs(*, now: datetime.datetime | None = None) -> dict:
    """
    Detect RUNNING ImportJobs whose lease has expired (e.g., worker SIGKILL/OOM/crash):
      1. If batch already reached COMMITTED (crash between DB commit and ImportJob update),
         cleanly finalize job -> COMPLETED without re-running commit (idempotent recovery!).
      2. Else if attempt_count < max_attempts, release lease and requeue -> QUEUED for retry.
      3. Else mark FAILED with clear timeout error and restore batch to VALIDATED (or FAILED for STAGE)
         so batches are NEVER permanently stuck in PROCESSING.
    """
    ref_now = now or timezone.now()
    reconciled_completed = 0
    requeued = 0
    marked_failed = 0

    with transaction.atomic():
        qs = ImportJob.objects.filter(
            status=ImportJob.Status.RUNNING,
            lease_expires_at__isnull=False,
            lease_expires_at__lte=ref_now,
        ).order_by("created_at")
        if connection.features.has_select_for_update_skip_locked:
            qs = qs.select_for_update(skip_locked=True)
        else:
            qs = qs.select_for_update()

        stale_jobs = list(qs)
        for job in stale_jobs:
            batch = ImportBatch.objects.select_for_update().get(pk=job.batch_id)
            if job.job_type == ImportJob.JobType.COMMIT and batch.status == ImportBatch.Status.COMMITTED:
                job.status = ImportJob.Status.COMPLETED
                job.processed_rows = batch.total_rows
                job.finished_at = ref_now
                job.lease_token = None
                job.lease_expires_at = None
                job.error_message = ""
                job.save(
                    update_fields=[
                        "status",
                        "processed_rows",
                        "finished_at",
                        "lease_token",
                        "lease_expires_at",
                        "error_message",
                        "updated_at",
                    ]
                )
                reconciled_completed += 1
                continue

            if job.job_type == ImportJob.JobType.STAGE and batch.status in {
                ImportBatch.Status.VALIDATED,
                ImportBatch.Status.NEEDS_REVIEW,
            }:
                job.status = ImportJob.Status.COMPLETED
                job.processed_rows = batch.total_rows
                job.finished_at = ref_now
                job.lease_token = None
                job.lease_expires_at = None
                job.save(
                    update_fields=[
                        "status",
                        "processed_rows",
                        "finished_at",
                        "lease_token",
                        "lease_expires_at",
                        "updated_at",
                    ]
                )
                reconciled_completed += 1
                continue

            if job.attempt_count < job.max_attempts:
                job.status = ImportJob.Status.QUEUED
                job.worker_id = ""
                job.lease_token = None
                job.lease_expires_at = None
                job.error_message = (
                    f"Lease worker kedaluwarsa pada percobaan {job.attempt_count}/{job.max_attempts}; "
                    "dijadwalkan ulang otomatis."
                )
                job.save(
                    update_fields=[
                        "status",
                        "worker_id",
                        "lease_token",
                        "lease_expires_at",
                        "error_message",
                        "updated_at",
                    ]
                )
                requeued += 1
            else:
                job.status = ImportJob.Status.FAILED
                job.finished_at = ref_now
                job.lease_token = None
                job.lease_expires_at = None
                job.error_message = (
                    f"Worker berhenti mendadak / melebihi batas percobaan ({job.attempt_count}/{job.max_attempts}). "
                    "Batch dikembalikan agar dapat diperiksa dan dijalankan ulang secara aman."
                )
                job.save(
                    update_fields=[
                        "status",
                        "finished_at",
                        "lease_token",
                        "lease_expires_at",
                        "error_message",
                        "updated_at",
                    ]
                )
                if job.job_type == ImportJob.JobType.COMMIT and batch.status == ImportBatch.Status.PROCESSING:
                    batch.status = ImportBatch.Status.VALIDATED
                    batch.save(update_fields=["status"])
                elif job.job_type == ImportJob.JobType.STAGE and batch.status in {
                    ImportBatch.Status.STAGING_QUEUED,
                    ImportBatch.Status.STAGING,
                }:
                    batch.status = ImportBatch.Status.FAILED
                    batch.save(update_fields=["status"])
                record_audit(
                    actor=None,
                    action="import.job_stale_failed",
                    object_type="ImportJob",
                    object_id=job.id,
                    summary=f"Memulihkan stale job {batch.batch_code} setelah batas percobaan worker terlampaui",
                )
                marked_failed += 1

    return {
        "reconciled_completed": reconciled_completed,
        "requeued": requeued,
        "marked_failed": marked_failed,
    }


def _claim_next_queued_job(*, worker_id: str | None = None, lease_seconds: int = DEFAULT_LEASE_SECONDS) -> ImportJob | None:
    """Atomically claim one QUEUED ImportJob using SKIP LOCKED + unique fencing lease_token."""
    reclaim_stale_import_jobs()
    now = timezone.now()
    wid = (worker_id or default_worker_id())[:80]
    token = uuid.uuid4()
    expires = now + datetime.timedelta(seconds=max(10, int(lease_seconds)))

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
        job.worker_id = wid
        job.lease_token = token
        job.heartbeat_at = now
        job.lease_expires_at = expires
        job.attempt_count = int(job.attempt_count or 0) + 1
        if job.started_at is None:
            job.started_at = now
        job.save(
            update_fields=[
                "status",
                "worker_id",
                "lease_token",
                "heartbeat_at",
                "lease_expires_at",
                "attempt_count",
                "started_at",
                "updated_at",
            ]
        )
        return ImportJob.objects.select_related("batch", "requested_by").get(pk=job.pk)


def renew_import_job_heartbeat(
    *,
    job_id,
    lease_token: uuid.UUID,
    processed_rows: int | None = None,
    total_rows: int | None = None,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
) -> bool:
    """Renew worker lease & progress ONLY if lease_token still owns the job (fencing guard against zombie workers)."""
    now = timezone.now()
    upd = {
        "heartbeat_at": now,
        "lease_expires_at": now + datetime.timedelta(seconds=max(10, int(lease_seconds))),
        "updated_at": now,
    }
    if processed_rows is not None:
        upd["processed_rows"] = processed_rows
    if total_rows is not None:
        upd["total_rows"] = total_rows
    updated = ImportJob.objects.filter(
        pk=job_id,
        status=ImportJob.Status.RUNNING,
        lease_token=lease_token,
    ).update(**upd)
    return updated == 1


def process_import_job(
    job: ImportJob,
    *,
    worker_id: str | None = None,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
) -> ImportJob:
    """Execute a claimed/queued ImportJob cleanly with fencing-token ownership checks and crash-safe state updates."""
    now = timezone.now()
    if job.status == ImportJob.Status.QUEUED or job.lease_token is None:
        token = uuid.uuid4()
        claimed = ImportJob.objects.filter(
            pk=job.pk,
            status__in=[ImportJob.Status.QUEUED, ImportJob.Status.RUNNING],
            lease_token=job.lease_token,
        ).update(
            status=ImportJob.Status.RUNNING,
            worker_id=(worker_id or default_worker_id())[:80],
            lease_token=token,
            heartbeat_at=now,
            lease_expires_at=now + datetime.timedelta(seconds=max(10, int(lease_seconds))),
            attempt_count=(job.attempt_count or 0) + (1 if job.status == ImportJob.Status.QUEUED else 0),
            started_at=job.started_at or now,
            updated_at=now,
        )
        if claimed == 0:
            job.refresh_from_db()
            return job
        job.refresh_from_db()

    claimed_token = job.lease_token

    def _assert_still_owner() -> None:
        still_ours = ImportJob.objects.filter(
            pk=job.pk,
            status=ImportJob.Status.RUNNING,
            lease_token=claimed_token,
        ).exists()
        if not still_ours:
            raise ValidationError("Lease worker telah diambil alih oleh worker lain (fencing guard).")

    def _on_progress(done: int, total: int) -> None:
        ok = renew_import_job_heartbeat(
            job_id=job.pk,
            lease_token=claimed_token,
            processed_rows=done,
            total_rows=total,
            lease_seconds=lease_seconds,
        )
        if not ok:
            raise ValidationError("Lease worker telah diambil alih oleh worker lain saat pembaruan progres.")

    try:
        _assert_still_owner()
        if job.job_type == ImportJob.JobType.STAGE:
            root = Path(settings.PRIVATE_STORAGE_ROOT).resolve()
            enc_path = (root / job.staging_file_path).resolve()
            if not str(enc_path).startswith(str(root) + os.sep) or not enc_path.exists():
                raise ValidationError("Berkas unggahan staging asinkron tidak ditemukan di penyimpanan privat.")
            plain_bytes, _, _ = decrypt_document_bytes(enc_path.read_bytes(), allow_legacy_plaintext=False)
            opts = job.staging_options or {}
            staged_batch = stage_into_existing_batch(
                actor=job.requested_by,
                batch=job.batch,
                file_bytes=plain_bytes,
                sheet_name=opts.get("sheet_name", ""),
                has_header=opts.get("has_header", "auto"),
                header_row=int(opts.get("header_row") or 1),
                column_map=opts.get("column_map"),
            )
            enc_path.unlink(missing_ok=True)
            done_rows = staged_batch.total_rows
            created_count = 0
        else:
            # Idempotency guard: if batch was already committed before a previous worker crash, do NOT re-commit
            job.batch.refresh_from_db()
            if job.batch.status == ImportBatch.Status.COMMITTED:
                created_count = 0
                done_rows = job.batch.total_rows
            else:
                created_count = commit_import_batch(
                    actor=job.requested_by,
                    batch=job.batch,
                    override_duplicate=job.override_duplicate,
                    override_reason=job.override_reason,
                    allow_processing_status=True,
                    progress_callback=_on_progress,
                )
                job.batch.refresh_from_db()
                done_rows = job.batch.total_rows

        finished_at = timezone.now()
        ImportJob.objects.filter(
            pk=job.pk,
            status=ImportJob.Status.RUNNING,
            lease_token=claimed_token,
        ).update(
            status=ImportJob.Status.COMPLETED,
            total_rows=done_rows,
            processed_rows=done_rows,
            created_count=created_count,
            finished_at=finished_at,
            lease_token=None,
            lease_expires_at=None,
            error_message="",
            updated_at=finished_at,
        )
    except Exception as exc:
        msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
        finished_at = timezone.now()
        # Only mark FAILED if this worker STILL holds the active lease_token (zombie worker CANNOT clobber a new owner!)
        updated = ImportJob.objects.filter(
            pk=job.pk,
            status=ImportJob.Status.RUNNING,
            lease_token=claimed_token,
        ).update(
            status=ImportJob.Status.FAILED,
            error_message=msg[:1000],
            finished_at=finished_at,
            lease_token=None,
            lease_expires_at=None,
            updated_at=finished_at,
        )
        if updated == 1:
            if job.job_type == ImportJob.JobType.COMMIT:
                ImportBatch.objects.filter(pk=job.batch_id, status=ImportBatch.Status.PROCESSING).update(
                    status=ImportBatch.Status.VALIDATED
                )
            else:
                ImportBatch.objects.filter(
                    pk=job.batch_id,
                    status__in=[ImportBatch.Status.STAGING_QUEUED, ImportBatch.Status.STAGING],
                ).update(status=ImportBatch.Status.FAILED)

    job.refresh_from_db()
    return job


def process_next_import_job(*, worker_id: str | None = None, lease_seconds: int = DEFAULT_LEASE_SECONDS) -> ImportJob | None:
    """Reclaim stale leases, claim one queued ImportJob, and execute it with fencing protection."""
    job = _claim_next_queued_job(worker_id=worker_id, lease_seconds=lease_seconds)
    if job is None:
        return None
    return process_import_job(job, worker_id=worker_id, lease_seconds=lease_seconds)
