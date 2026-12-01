"""Two-layer authorized Purge Engine, Purge Preview fingerprinting, ReportRun file expiry, and Backup Reconciliation."""
import datetime
import json
import os
from pathlib import Path

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.analytics.models import ReportRun
from apps.audit.services import record_audit
from apps.cases.models import FollowUpCase
from apps.notifications.models import Notification
from apps.notifications.services import notify_role
from apps.participants.models import ScreeningRecord
from apps.retention.crypto import sha256_hex
from apps.retention.deletion_ledger import append_deletion_entries
from apps.retention.export_services import verify_retention_export
from apps.retention.models import (
    DeletionManifest,
    LifecycleEvent,
    LifecycleState,
    RetentionBatch,
    RetentionExport,
)
from apps.retention.policies import (
    UNRESOLVED_CASE_STATUSES,
    evaluate_retention_eligibility,
    get_active_retention_policy,
)
from apps.screening.models import RiskIndicator, ScoringExecution, ScreeningResult

VALID_SIJARA_ENVIRONMENTS = {"LOCAL", "SIMULATION", "STAGING", "PRODUCTION", "TEST"}
SIMULATION_ALLOWED_ENVIRONMENTS = {"LOCAL", "SIMULATION", "TEST"}


def get_authoritative_environment() -> str:
    """
    Return the authoritative application environment from settings.SIJARA_ENVIRONMENT.
    Fails closed if missing, empty, or unrecognized. NEVER inspects clinical algorithm state.
    """
    env = (getattr(settings, "SIJARA_ENVIRONMENT", "") or "").strip().upper()
    if env not in VALID_SIJARA_ENVIRONMENTS:
        raise ValidationError(
            "Konfigurasi SIJARA_ENVIRONMENT tidak valid atau kosong; eksekusi purge diblokir (fail-closed)."
        )
    return env


def _compute_preview_fingerprint(screenings: list[ScreeningRecord]) -> tuple[dict, str]:
    items = sorted(
        [{"id": str(s.id), "code": s.screening_code, "updated": f"{s.created_at.isoformat()}|{s.screening_date}|{s.verification_status}|{s.consent_status}"} for s in screenings],
        key=lambda x: x["id"],
    )
    snapshot = {
        "screening_ids": [i["id"] for i in items],
        "screening_codes": [i["code"] for i in items],
        "records": items,
        "counts_by_dataset": {"screenings": len(items)},
    }
    fp = sha256_hex(json.dumps(items, sort_keys=True).encode("utf-8"))
    return snapshot, fp


@transaction.atomic
def create_retention_batch(
    *,
    admin_user: User,
    reference_year: int | None = None,
    is_dry_run: bool = True,
) -> RetentionBatch:
    if not admin_user or not admin_user.is_admin_role:
        raise PermissionDenied("Hanya Administrator yang dapat memulai batch retensi.")

    pol = get_active_retention_policy()
    ref_year = reference_year or timezone.localdate().year
    cutoff_year = ref_year - pol.operational_years_retained

    # Prevent concurrent active locked job for the same cutoff year
    if RetentionBatch.objects.filter(cutoff_year=cutoff_year, lock_active=True).exists():
        raise ValidationError(f"Batch retensi untuk tahun <= {cutoff_year} sedang berjalan secara bersamaan.")

    elig = evaluate_retention_eligibility(reference_year=ref_year, policy=pol)
    state = (
        LifecycleState.REVIEW_REQUIRED
        if elig["review_required_screenings"]
        else (LifecycleState.ARCHIVE_REQUIRED if elig["unresolved_cases_to_archive"] else LifecycleState.EXPORT_REQUIRED)
    )
    batch = RetentionBatch.objects.create(
        reference_year=ref_year,
        cutoff_year=cutoff_year,
        is_dry_run=is_dry_run,
        is_simulation_run=(get_authoritative_environment() in SIMULATION_ALLOWED_ENVIRONMENTS),
        lifecycle_state=state,
        summary_counts={
            "active_screenings": elig["active_screenings_count"],
            "expired_eligible_screenings": len(elig["expired_eligible_screenings"]),
            "held_screenings": len(elig["held_screenings"]),
            "review_required_screenings": len(elig["review_required_screenings"]),
            "unresolved_cases_to_archive": len(elig["unresolved_cases_to_archive"]),
            "protected_multi_year_participants": len(elig["protected_multi_year_participants"]),
        },
        created_by=admin_user,
    )
    LifecycleEvent.objects.create(
        batch=batch,
        event_type="retention.batch_created",
        object_type="RetentionBatch",
        object_id=str(batch.id),
        new_state=state,
        summary=f"Batch {batch.batch_code} dibuat (tahun <= {cutoff_year}, dry_run={is_dry_run})",
        actor=admin_user,
    )
    return batch


@transaction.atomic
def generate_purge_preview(*, admin_user: User, batch: RetentionBatch) -> dict:
    """Generate exact candidate snapshot & SHA-256 fingerprint before purge authorization."""
    if not admin_user or not admin_user.is_admin_role:
        raise PermissionDenied("Hanya Administrator yang dapat membuat Purge Preview.")

    elig = evaluate_retention_eligibility(reference_year=batch.reference_year)
    snapshot, fp = _compute_preview_fingerprint(elig["expired_eligible_screenings"])

    batch.preview_snapshot = snapshot
    batch.preview_fingerprint = fp
    batch.preview_generated_at = timezone.now()
    if batch.lifecycle_state == LifecycleState.EXPORT_COMPLETED:
        batch.lifecycle_state = LifecycleState.PURGE_PENDING
    batch.save(update_fields=["preview_snapshot", "preview_fingerprint", "preview_generated_at", "lifecycle_state", "updated_at"])

    LifecycleEvent.objects.create(
        batch=batch,
        event_type="purge.preview_generated",
        object_type="RetentionBatch",
        object_id=str(batch.id),
        new_state=batch.lifecycle_state,
        summary=f"Purge Preview {batch.batch_code}: {len(snapshot['screening_ids'])} skrining kandidat (fp={fp[:12]})",
        actor=admin_user,
    )
    return {"snapshot": snapshot, "fingerprint": fp}


@transaction.atomic
def execute_authorized_purge(
    *,
    admin_user: User,
    batch: RetentionBatch,
    justification: str,
    dry_run: bool = False,
) -> dict:
    """
    Execute controlled permanent deletion with 2-layer safeguards:
    - Production purge disabled unless RetentionPolicy.production_purge_approved=True
    - Requires ADMIN, mandatory justification, completed Purge Preview, verified EXPORT_COMPLETED + valid SHA-256,
      zero unarchived unresolved expired cases, zero active LegalHolds, and fingerprint revalidation.
    """
    if not admin_user or not admin_user.is_admin_role:
        raise PermissionDenied("Hanya Administrator yang berwenang mengeksekusi penghapusan permanen.")
    if not (justification or "").strip():
        raise ValidationError("Justifikasi tertulis wajib diisi sebelum eksekusi purge.")

    # Row-level PostgreSQL lock on RetentionBatch inside transaction.atomic() to serialize concurrent purge attempts
    batch = RetentionBatch.objects.select_for_update().get(pk=batch.pk)
    if batch.lifecycle_state == LifecycleState.PURGED:
        raise ValidationError(f"Batch {batch.batch_code} sudah selesai dihapus (pencegahan eksekusi ganda).")
    if batch.lock_active:
        raise ValidationError("Batch retensi sedang dikunci oleh proses lain.")

    env = get_authoritative_environment()
    pol = get_active_retention_policy()
    # Authoritative environment check (fail-closed): NEVER trust batch.is_simulation_run or MMYS algorithm status!
    if env in {"PRODUCTION", "STAGING"} and not dry_run and not pol.production_purge_approved:
        raise ValidationError(
            f"Penghapusan permanen pada lingkungan {env} terkunci (RetentionPolicy.production_purge_approved = False). "
            "Diperlukan persetujuan formal kebijakan retensi sebelum purge produksi."
        )

    if not batch.preview_fingerprint or not batch.preview_snapshot:
        raise ValidationError("Purge Preview wajib dibuat terlebih dahulu sebelum otorisasi penghapusan.")

    if batch.lifecycle_state == LifecycleState.REVIEW_REQUIRED:
        raise ValidationError("Purge diblokir: masih terdapat data berstatus REVIEW_REQUIRED (tanggal kosong/tidak valid).")

    # Verify export exists, is marked verified, and passes live SHA-256 & readability check
    verified_exp = RetentionExport.objects.filter(batch=batch, verified=True).order_by("-verified_at").first()
    if verified_exp is None or not verify_retention_export(verified_exp):
        raise ValidationError("Purge diblokir: export historis belum berstatus EXPORT_COMPLETED atau checksum SHA-256 gagal.")

    elig = evaluate_retention_eligibility(reference_year=batch.reference_year, policy=pol)
    if elig["review_required_screenings"]:
        raise ValidationError("Purge diblokir: ditemukan catatan dengan tanggal kosong/tidak valid.")
    if elig["unresolved_cases_to_archive"]:
        raise ValidationError(
            f"Purge diblokir: masih ada {len(elig['unresolved_cases_to_archive'])} kasus belum selesai (unresolved) yang belum diarsipkan."
        )

    # Revalidate candidates against preview snapshot: exclude any record changed or newly held after preview
    preview_records = {r["id"]: r["updated"] for r in batch.preview_snapshot.get("records", [])}
    current_eligible = {str(s.id): s for s in elig["expired_eligible_screenings"]}

    approved_to_delete: list[ScreeningRecord] = []
    excluded_changed: list[str] = []
    for sid, prev_upd in preview_records.items():
        scr = current_eligible.get(sid)
        if scr is None:
            excluded_changed.append(sid)
            continue
        curr_sig = f"{scr.created_at.isoformat()}|{scr.screening_date}|{scr.verification_status}|{scr.consent_status}"
        if curr_sig != prev_upd:
            excluded_changed.append(sid)
            continue
        # Ensure no unresolved or non-archived FollowUpCase references this screening
        if FollowUpCase.objects.filter(source_screening=scr, status__in=UNRESOLVED_CASE_STATUSES).exists():
            excluded_changed.append(sid)
            continue
        approved_to_delete.append(scr)

    if dry_run:
        LifecycleEvent.objects.create(
            batch=batch,
            event_type="purge.dry_run",
            object_type="RetentionBatch",
            object_id=str(batch.id),
            summary=(
                f"Dry-run purge {batch.batch_code}: {len(approved_to_delete)} kandidat siap hapus, "
                f"{len(excluded_changed)} dikecualikan (tanpa mengubah data)"
            ),
            actor=admin_user,
        )
        return {
            "dry_run": True,
            "would_delete_screenings": len(approved_to_delete),
            "excluded_changed": len(excluded_changed),
        }

    # Acquire lock and perform transaction-safe dependency-aware deletion
    batch.lock_active = True
    batch.save(update_fields=["lock_active"])
    try:
        purged_screening_ids = []
        purged_result_ids = []
        purged_risk_ids = []

        candidate_ids = sorted(s.id for s in approved_to_delete)
        locked_screenings = list(
            ScreeningRecord.objects.select_for_update().filter(id__in=candidate_ids).order_by("id")
        )
        ledger_items = []
        for scr in locked_screenings:
            # Revalidate under row lock: skip if any FollowUpCase was linked concurrently
            if FollowUpCase.objects.filter(source_screening=scr).exists():
                excluded_changed.append(str(scr.id))
                continue
            res_ids = list(ScreeningResult.objects.filter(screening=scr).order_by("id").values_list("id", flat=True))
            ri_ids = list(RiskIndicator.objects.filter(screening=scr).order_by("id").values_list("id", flat=True))
            RiskIndicator.objects.filter(screening=scr).delete()
            ScreeningResult.objects.filter(screening=scr).delete()
            ScoringExecution.objects.filter(screening=scr).delete()
            purged_screening_ids.append(str(scr.id))
            purged_result_ids.extend(str(i) for i in res_ids)
            purged_risk_ids.extend(str(i) for i in ri_ids)
            ledger_items.append({
                "entity_type": "SCREENING_RECORD",
                "record_id": str(scr.id),
                "event_type": "RETENTION_PURGE",
                "reason_ref": f"{batch.batch_code}:{justification.strip()[:80]}",
            })
            for rid in res_ids:
                ledger_items.append({
                    "entity_type": "SCREENING_RESULT",
                    "record_id": str(rid),
                    "event_type": "RETENTION_PURGE",
                    "reason_ref": batch.batch_code,
                })
            for ri_id in ri_ids:
                ledger_items.append({
                    "entity_type": "RISK_INDICATOR",
                    "record_id": str(ri_id),
                    "event_type": "RETENTION_PURGE",
                    "reason_ref": batch.batch_code,
                })
            scr.delete()

        purged_payload = {
            "screenings": purged_screening_ids,
            "screening_results": purged_result_ids,
            "risk_indicators": purged_risk_ids,
            "excluded_changed_or_protected": excluded_changed,
        }
        manifest_sha = sha256_hex(json.dumps(purged_payload, sort_keys=True).encode("utf-8"))
        del_manifest = DeletionManifest.objects.create(
            batch=batch,
            purged_entities=purged_payload,
            total_purged_count=len(purged_screening_ids),
            manifest_sha256=manifest_sha,
            authorized_by=admin_user,
        )

        batch.lifecycle_state = LifecycleState.PURGED
        batch.purge_authorized_by = admin_user
        batch.purge_authorized_at = timezone.now()
        batch.purge_justification = justification.strip()
        batch.lock_active = False
        batch.save(
            update_fields=[
                "lifecycle_state",
                "purge_authorized_by",
                "purge_authorized_at",
                "purge_justification",
                "lock_active",
                "updated_at",
            ]
        )

        LifecycleEvent.objects.create(
            batch=batch,
            event_type="purge.completed",
            object_type="DeletionManifest",
            object_id=str(del_manifest.id),
            previous_state=LifecycleState.PURGE_PENDING,
            new_state=LifecycleState.PURGED,
            summary=f"Purge {batch.batch_code} selesai ({len(purged_screening_ids)} skrining dihapus, {len(excluded_changed)} dikecualikan, manifest {del_manifest.manifest_code})",
            actor=admin_user,
        )
        record_audit(
            actor=admin_user,
            action="retention.purge_completed",
            object_type="DeletionManifest",
            object_id=del_manifest.id,
            summary=f"Menyelesaikan penghapusan permanen {batch.batch_code} ({len(purged_screening_ids)} skrining)",
        )
        notify_role(
            role=User.Role.PJ_KESWA,
            category=Notification.Category.CASE_REVIEW_REQUIRED,
            title=f"Retensi Purge {batch.batch_code} Selesai",
            message=f"{len(purged_screening_ids)} catatan skrining kedaluwarsa dihapus permanen (manifest {del_manifest.manifest_code}).",
            action_url="/retensi/dashboard/",
            exclude_user=admin_user,
        )
        if ledger_items:
            items_snapshot = list(ledger_items)
            transaction.on_commit(lambda: append_deletion_entries(items=items_snapshot))

        return {
            "dry_run": False,
            "deleted_screenings": len(purged_screening_ids),
            "excluded_changed": len(excluded_changed),
            "deletion_manifest_code": del_manifest.manifest_code,
            "ledger_entries_scheduled": len(ledger_items),
            "ledger_entries_appended": len(ledger_items),
        }
    finally:
        if batch.lock_active:
            batch.lock_active = False
            batch.save(update_fields=["lock_active"])


@transaction.atomic
def purge_expired_report_run_files(*, actor: User | None = None, now: datetime.datetime | None = None) -> dict:
    """
    Automatically delete expired ReportRun physical files (default: 7d sensitive, 90d non-sensitive)
    calculated strictly from created_at (never reset by downloads), preserving immutable ReportRun metadata.
    """
    pol = get_active_retention_policy()
    current_dt = now or timezone.now()
    sens_cutoff = current_dt - datetime.timedelta(days=pol.sensitive_report_retention_days)
    nonsens_cutoff = current_dt - datetime.timedelta(days=pol.nonsensitive_report_retention_days)

    expired_runs = list(
        ReportRun.objects.filter(include_sensitive=True, created_at__lte=sens_cutoff).exclude(stored_relative_path="")
    ) + list(
        ReportRun.objects.filter(include_sensitive=False, created_at__lte=nonsens_cutoff).exclude(stored_relative_path="")
    )

    root = Path(settings.PRIVATE_STORAGE_ROOT)
    deleted_codes = []
    for run in expired_runs:
        fpath = root / run.stored_relative_path
        if fpath.exists():
            os.remove(fpath)
            deleted_codes.append(run.report_code)
            LifecycleEvent.objects.create(
                event_type="report_file.expired_purged",
                object_type="ReportRun",
                object_id=str(run.id),
                summary=(
                    f"Berkas fisik {run.report_code} ({'sensitif 7h' if run.include_sensitive else 'non-sensitif 90h'}) "
                    "kedaluwarsa dan dihapus aman; metadata ReportRun tetap dipertahankan."
                ),
                actor=actor if (actor and getattr(actor, "is_authenticated", False)) else None,
            )

    manifest_code = ""
    if deleted_codes:
        payload = {"expired_report_run_codes": deleted_codes}
        dm = DeletionManifest.objects.create(
            purged_entities=payload,
            total_purged_count=len(deleted_codes),
            manifest_sha256=sha256_hex(json.dumps(payload, sort_keys=True).encode("utf-8")),
            authorized_by=actor if (actor and getattr(actor, "is_authenticated", False)) else None,
        )
        manifest_code = dm.manifest_code

    return {"purged_report_files": len(deleted_codes), "report_codes": deleted_codes, "manifest_code": manifest_code}


def reconcile_backup_restoration(*, admin_user: User, candidate_screening_ids: list[str]) -> dict:
    """Prevent previously permanently purged records from being silently reintroduced during backup restoration."""
    if not admin_user or not admin_user.is_admin_role:
        raise PermissionDenied("Hanya Administrator yang dapat menjalankan rekonsiliasi restorasi backup.")

    purged_all: set[str] = set()
    for dm in DeletionManifest.objects.all():
        for sid in dm.purged_entities.get("screenings", []):
            purged_all.add(str(sid))

    blocked = [str(s) for s in candidate_screening_ids if str(s) in purged_all]
    allowed = [str(s) for s in candidate_screening_ids if str(s) not in purged_all]
    return {"blocked_reintroduction_ids": blocked, "allowed_restore_ids": allowed}
