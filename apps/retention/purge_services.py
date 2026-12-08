"""Two-layer authorized Purge Engine, Purge Preview fingerprinting, ReportRun file expiry, and Backup Reconciliation."""
import datetime
import json
import os
import uuid
from pathlib import Path

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.analytics.models import ReportRun
from apps.audit.services import record_audit
from apps.cases.models import FollowUpCase
from apps.notifications.models import Notification
from apps.notifications.services import notify_role
from apps.participants.models import ScreeningRecord
from apps.retention.crypto import sha256_hex
from apps.retention.deletion_ledger import (
    ledger_file_lock,
    record_purge_aborted,
    record_purge_committed,
    record_purge_intent,
    resolve_ledger_paths,
    verify_deletion_ledger,
)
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


def execute_authorized_purge(
    *,
    admin_user: User,
    batch: RetentionBatch,
    justification: str,
    dry_run: bool = False,
    _crash_after_intent: bool = False,
    _crash_after_db_commit: bool = False,
    _crash_before_checkpoint: bool = False,
) -> dict:
    """
    Execute controlled permanent deletion with 2-layer safeguards & two-phase write-ahead ledger protocol:
    - Production purge disabled unless RetentionPolicy.production_purge_approved=True
    - Cross-process ledger lock + row-level DB lock serialize concurrent batches cleanly
    - Step 1: Write durable PURGE_INTENT to external ledger BEFORE DB commit (when running standalone)
    - Step 2: Execute DB deletes + DeletionManifest + LifecycleState.PURGED inside transaction.atomic()
              (on DB rollback/error, immediately writes durable PURGE_ABORTED so rolled-back records stay available)
    - Step 3: Write durable RETENTION_PURGE + PURGE_COMMITTED + fsync checkpoint AFTER DB commit
    - Reported ledger_entries_appended strictly reflects entries durably fsynced to disk.
    """
    if not admin_user or not admin_user.is_admin_role:
        raise PermissionDenied("Hanya Administrator yang berwenang mengeksekusi penghapusan permanen.")
    if not (justification or "").strip():
        raise ValidationError("Justifikasi tertulis wajib diisi sebelum eksekusi purge.")

    # Fail closed BEFORE any DB or ledger mutation if called inside an outer DB transaction:
    # an outer transaction prevents guaranteeing two-phase write-ahead PURGE_INTENT -> DB commit -> PURGE_COMMITTED durability.
    if not dry_run and connection.in_atomic_block:
        raise ValidationError(
            "Eksekusi purge permanen tidak diizinkan di dalam blok transaksi DB luar (transaction.atomic) "
            "karena memotong jaminan durabilitas two-phase deletion ledger (fail-closed). "
            "Jalankan execute_authorized_purge di luar transaksi luar."
        )

    intent_id = f"INT-{batch.batch_code}-{uuid.uuid4().hex[:10].upper()}"
    intent_written = False
    db_committed = False
    ledger_items: list[dict] = []
    purged_screening_ids: list[str] = []
    excluded_changed: list[str] = []
    del_manifest_code = ""
    batch_code = batch.batch_code

    def _run_db_phase() -> tuple[dict | None, list[dict], list[str], list[str], str, str]:
        nonlocal intent_written
        with transaction.atomic():
            locked_batch = RetentionBatch.objects.select_for_update().get(pk=batch.pk)
            if locked_batch.lifecycle_state == LifecycleState.PURGED:
                raise ValidationError(f"Batch {locked_batch.batch_code} sudah selesai dihapus (pencegahan eksekusi ganda).")
            if locked_batch.lock_active:
                raise ValidationError("Batch retensi sedang dikunci oleh proses lain.")

            env = get_authoritative_environment()
            pol = get_active_retention_policy()
            if env in {"PRODUCTION", "STAGING"} and not dry_run and not pol.production_purge_approved:
                raise ValidationError(
                    f"Penghapusan permanen pada lingkungan {env} terkunci (RetentionPolicy.production_purge_approved = False). "
                    "Diperlukan persetujuan formal kebijakan retensi sebelum purge produksi."
                )

            if not locked_batch.preview_fingerprint or not locked_batch.preview_snapshot:
                raise ValidationError("Purge Preview wajib dibuat terlebih dahulu sebelum otorisasi penghapusan.")

            if locked_batch.lifecycle_state == LifecycleState.REVIEW_REQUIRED:
                raise ValidationError("Purge diblokir: masih terdapat data berstatus REVIEW_REQUIRED (tanggal kosong/tidak valid).")

            verified_exp = RetentionExport.objects.filter(batch=locked_batch, verified=True).order_by("-verified_at").first()
            if verified_exp is None or not verify_retention_export(verified_exp):
                raise ValidationError("Purge diblokir: export historis belum berstatus EXPORT_COMPLETED atau checksum SHA-256 gagal.")

            elig = evaluate_retention_eligibility(reference_year=locked_batch.reference_year, policy=pol)
            if elig["review_required_screenings"]:
                raise ValidationError("Purge diblokir: ditemukan catatan dengan tanggal kosong/tidak valid.")
            if elig["unresolved_cases_to_archive"]:
                raise ValidationError(
                    f"Purge diblokir: masih ada {len(elig['unresolved_cases_to_archive'])} kasus belum selesai (unresolved) yang belum diarsipkan."
                )

            preview_records = {r["id"]: r["updated"] for r in locked_batch.preview_snapshot.get("records", [])}
            current_eligible = {str(s.id): s for s in elig["expired_eligible_screenings"]}

            approved_to_delete: list[ScreeningRecord] = []
            local_excluded: list[str] = []
            for sid, prev_upd in preview_records.items():
                scr = current_eligible.get(sid)
                if scr is None:
                    local_excluded.append(sid)
                    continue
                curr_sig = f"{scr.created_at.isoformat()}|{scr.screening_date}|{scr.verification_status}|{scr.consent_status}"
                if curr_sig != prev_upd:
                    local_excluded.append(sid)
                    continue
                if FollowUpCase.objects.filter(source_screening=scr, status__in=UNRESOLVED_CASE_STATUSES).exists():
                    local_excluded.append(sid)
                    continue
                approved_to_delete.append(scr)

            if dry_run:
                LifecycleEvent.objects.create(
                    batch=locked_batch,
                    event_type="purge.dry_run",
                    object_type="RetentionBatch",
                    object_id=str(locked_batch.id),
                    summary=(
                        f"Dry-run purge {locked_batch.batch_code}: {len(approved_to_delete)} kandidat siap hapus, "
                        f"{len(local_excluded)} dikecualikan (tanpa mengubah data)"
                    ),
                    actor=admin_user,
                )
                return (
                    {
                        "dry_run": True,
                        "would_delete_screenings": len(approved_to_delete),
                        "excluded_changed": len(local_excluded),
                    },
                    [],
                    [],
                    local_excluded,
                    "",
                    locked_batch.batch_code,
                )

            locked_batch.lock_active = True
            locked_batch.save(update_fields=["lock_active"])
            try:
                local_purged_scr: list[str] = []
                local_purged_res: list[str] = []
                local_purged_ri: list[str] = []
                local_items: list[dict] = []

                candidate_ids = sorted(s.id for s in approved_to_delete)
                locked_screenings = list(
                    ScreeningRecord.objects.select_for_update().filter(id__in=candidate_ids).order_by("id")
                )
                for scr in locked_screenings:
                    if FollowUpCase.objects.filter(source_screening=scr).exists():
                        local_excluded.append(str(scr.id))
                        continue
                    res_ids = list(ScreeningResult.objects.filter(screening=scr).order_by("id").values_list("id", flat=True))
                    ri_ids = list(RiskIndicator.objects.filter(screening=scr).order_by("id").values_list("id", flat=True))
                    local_purged_scr.append(str(scr.id))
                    local_purged_res.extend(str(i) for i in res_ids)
                    local_purged_ri.extend(str(i) for i in ri_ids)
                    local_items.append({
                        "entity_type": "SCREENING_RECORD",
                        "record_id": str(scr.id),
                        "event_type": "RETENTION_PURGE",
                        "reason_ref": f"{locked_batch.batch_code}:{justification.strip()[:80]}",
                    })
                    for rid in res_ids:
                        local_items.append({
                            "entity_type": "SCREENING_RESULT",
                            "record_id": str(rid),
                            "event_type": "RETENTION_PURGE",
                            "reason_ref": locked_batch.batch_code,
                        })
                    for ri_id in ri_ids:
                        local_items.append({
                            "entity_type": "RISK_INDICATOR",
                            "record_id": str(ri_id),
                            "event_type": "RETENTION_PURGE",
                            "reason_ref": locked_batch.batch_code,
                        })

                purged_payload = {
                    "screenings": local_purged_scr,
                    "screening_results": local_purged_res,
                    "risk_indicators": local_purged_ri,
                    "excluded_changed_or_protected": local_excluded,
                }
                manifest_sha = sha256_hex(json.dumps(purged_payload, sort_keys=True).encode("utf-8"))

                # Step 1 (Write-Ahead): ALWAYS durably record PURGE_INTENT BEFORE DB commit
                if local_items:
                    record_purge_intent(
                        intent_id=intent_id,
                        batch_code=locked_batch.batch_code,
                        payload_sha256=manifest_sha,
                    )
                    intent_written = True
                    if _crash_after_intent:
                        raise RuntimeError("Simulated crash after PURGE_INTENT before DB commit")

                # Execute actual row deletions inside atomic DB transaction
                for scr in locked_screenings:
                    if str(scr.id) not in local_purged_scr:
                        continue
                    RiskIndicator.objects.filter(screening=scr).delete()
                    ScreeningResult.objects.filter(screening=scr).delete()
                    ScoringExecution.objects.filter(screening=scr).delete()
                    scr.delete()

                del_manifest = DeletionManifest.objects.create(
                    batch=locked_batch,
                    purged_entities=purged_payload,
                    total_purged_count=len(local_purged_scr),
                    manifest_sha256=manifest_sha,
                    authorized_by=admin_user,
                )

                locked_batch.lifecycle_state = LifecycleState.PURGED
                locked_batch.purge_authorized_by = admin_user
                locked_batch.purge_authorized_at = timezone.now()
                locked_batch.purge_justification = justification.strip()
                locked_batch.lock_active = False
                locked_batch.save(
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
                    batch=locked_batch,
                    event_type="purge.completed",
                    object_type="DeletionManifest",
                    object_id=str(del_manifest.id),
                    previous_state=LifecycleState.PURGE_PENDING,
                    new_state=LifecycleState.PURGED,
                    summary=f"Purge {locked_batch.batch_code} selesai ({len(local_purged_scr)} skrining dihapus, {len(local_excluded)} dikecualikan, manifest {del_manifest.manifest_code})",
                    actor=admin_user,
                )
                record_audit(
                    actor=admin_user,
                    action="retention.purge_completed",
                    object_type="DeletionManifest",
                    object_id=del_manifest.id,
                    summary=f"Menyelesaikan penghapusan permanen {locked_batch.batch_code} ({len(local_purged_scr)} skrining)",
                )
                notify_role(
                    role=User.Role.PJ_KESWA,
                    category=Notification.Category.CASE_REVIEW_REQUIRED,
                    title=f"Retensi Purge {locked_batch.batch_code} Selesai",
                    message=f"{len(local_purged_scr)} catatan skrining kedaluwarsa telah dihapus permanen. Manifest: {del_manifest.manifest_code}.",
                )
                return None, local_items, local_purged_scr, local_excluded, del_manifest.manifest_code, locked_batch.batch_code
            except Exception:
                locked_batch.lock_active = False
                locked_batch.save(update_fields=["lock_active"])
                raise

    with ledger_file_lock():
        try:
            dry_result, ledger_items, purged_screening_ids, excluded_changed, del_manifest_code, batch_code = _run_db_phase()
            if dry_result is not None:
                return dry_result
            db_committed = True
        except Exception:
            if intent_written and not _crash_after_intent:
                record_purge_aborted(
                    intent_id=intent_id,
                    batch_code=batch_code,
                    reason="db_transaction_rollback",
                )
            raise

        persisted_count = 0
        if ledger_items:
            if _crash_after_db_commit:
                raise RuntimeError("Simulated crash after DB commit before ledger PURGE_COMMITTED write")

            if _crash_before_checkpoint:
                record_purge_committed(
                    intent_id=intent_id,
                    batch_code=batch_code,
                    entity_items=ledger_items,
                    update_checkpoint=False,
                )
                raise RuntimeError("Simulated crash after ledger JSONL append before checkpoint update")

            ledger_res = record_purge_committed(
                intent_id=intent_id,
                batch_code=batch_code,
                entity_items=ledger_items,
                update_checkpoint=True,
            )
            persisted_count = sum(
                1 for e in ledger_res.get("entries", []) if e.get("event_type") == "RETENTION_PURGE"
            )

        return {
            "dry_run": False,
            "deleted_screenings": len(purged_screening_ids),
            "excluded_changed": len(excluded_changed),
            "deletion_manifest_code": del_manifest_code,
            "intent_id": intent_id,
            "ledger_entries_scheduled": len(ledger_items),
            "ledger_entries_appended": persisted_count,
            "ledger_commit_pending": False,
            "db_committed": db_committed,
        }

def _maintenance_lock_path() -> Path:
    base_dir = Path(getattr(settings, "DELETION_LEDGER_DIR", Path(settings.BASE_DIR) / "external_governance"))
    return base_dir / "maintenance.lock"


def verify_deletion_ledger_before_report_purge() -> tuple[str, int]:
    """
    P09-08: Fail-closed deletion ledger integrity verification enforced for EVERY
    ReportRun purge pathway (CLI commands, dashboard POST, and direct service calls).
    Returns (ledger_status, last_seq) or raises ValidationError on any anomaly.
    """
    ledger_path, checkpoint_path, used_legacy = resolve_ledger_paths()
    has_batch_manifest = DeletionManifest.objects.filter(batch__isnull=False).exists()
    has_purge_history = LifecycleEvent.objects.filter(event_type="purge.completed").exists()
    ledger_expected = ledger_path.exists() or checkpoint_path.exists() or has_batch_manifest or has_purge_history

    if not ledger_expected:
        return "not_initialized", 0

    if not ledger_path.exists():
        raise ValidationError(
            "Verifikasi integritas deletion ledger gagal (fail-closed): "
            "riwayat purge atau checkpoint ditemukan tetapi berkas deletion ledger hilang; "
            "seluruh operasi penghapusan dibatalkan."
        )

    verified = verify_deletion_ledger(
        ledger_path=ledger_path,
        checkpoint_path=checkpoint_path,
        require_checkpoint=True,
    )
    return ("verified_legacy" if used_legacy else "verified"), verified["last_seq"]


def purge_expired_report_run_files(*, actor: User | None = None, now: datetime.datetime | None = None) -> dict:
    """
    Automatically delete expired ReportRun physical files (default: 7d sensitive, 90d non-sensitive)
    calculated strictly from created_at (never reset by downloads), preserving immutable ReportRun metadata.
    P09-08: Always acquires cross-process maintenance.lock and verifies external deletion ledger
    fail-closed BEFORE deleting any physical ReportRun file.
    """
    with ledger_file_lock(_maintenance_lock_path()):
        ledger_status, ledger_seq = verify_deletion_ledger_before_report_purge()

        with transaction.atomic():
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

        return {
            "purged_report_files": len(deleted_codes),
            "report_codes": deleted_codes,
            "manifest_code": manifest_code,
            "deletion_ledger_status": ledger_status,
            "deletion_ledger_last_seq": ledger_seq,
        }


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
