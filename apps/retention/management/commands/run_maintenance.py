"""Routine SIJARA maintenance command: verify deletion ledger integrity BEFORE deleting expired ReportRun files."""
import json
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.retention.deletion_ledger import (
    ledger_file_lock,
    resolve_ledger_paths,
    verify_deletion_ledger,
)
from apps.retention.models import DeletionManifest, LifecycleEvent
from apps.retention.purge_services import purge_expired_report_run_files


def _maintenance_lock_path() -> Path:
    base_dir = Path(getattr(settings, "DELETION_LEDGER_DIR", Path(settings.BASE_DIR) / "external_governance"))
    return base_dir / "maintenance.lock"


def _maintenance_status_path() -> Path:
    base_dir = Path(getattr(settings, "DELETION_LEDGER_DIR", Path(settings.BASE_DIR) / "external_governance"))
    return base_dir / "maintenance_last_run.json"


def run_locked_verified_report_purge() -> dict:
    """
    P09-08: Single unified, cross-process-locked verify-before-delete routine shared by BOTH
    `run_maintenance` and `purge_expired_reports` so NO report-deletion pathway can bypass
    deletion-ledger verification or concurrent locking.
    """
    with ledger_file_lock(_maintenance_lock_path()):
        ledger_path, checkpoint_path, used_legacy = resolve_ledger_paths()
        ledger_status = "not_initialized"
        ledger_seq = 0

        has_batch_manifest = DeletionManifest.objects.filter(batch__isnull=False).exists()
        has_purge_history = LifecycleEvent.objects.filter(event_type="purge.completed").exists()
        ledger_expected = ledger_path.exists() or checkpoint_path.exists() or has_batch_manifest or has_purge_history

        if ledger_expected:
            if not ledger_path.exists():
                raise CommandError(
                    "Verifikasi integritas deletion ledger gagal (fail-closed): "
                    "riwayat purge atau checkpoint ditemukan tetapi berkas deletion ledger hilang; "
                    "seluruh operasi penghapusan dibatalkan."
                )
            try:
                verified = verify_deletion_ledger(
                    ledger_path=ledger_path,
                    checkpoint_path=checkpoint_path,
                    require_checkpoint=True,
                )
                ledger_status = "verified_legacy" if used_legacy else "verified"
                ledger_seq = verified["last_seq"]
            except ValidationError as exc:
                msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
                raise CommandError(
                    f"Verifikasi integritas deletion ledger gagal (fail-closed) sebelum penghapusan: {msg}"
                ) from exc

        report_res = purge_expired_report_run_files()
        summary = {
            "completed_at_utc": timezone.now().isoformat(),
            "purged_report_files": report_res["purged_report_files"],
            "report_codes": report_res["report_codes"],
            "manifest_code": report_res.get("manifest_code"),
            "deletion_ledger_status": ledger_status,
            "deletion_ledger_last_seq": ledger_seq,
        }
        try:
            status_file = _maintenance_status_path()
            status_file.parent.mkdir(parents=True, exist_ok=True)
            status_file.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass
        return summary


class Command(BaseCommand):
    help = (
        "Menjalankan pemeliharaan rutin SIJARA secara fail-closed: verifikasi integritas deletion ledger "
        "terlebih dahulu (dengan penguncian lintas-proses) sebelum menghapus berkas fisik ReportRun kedaluwarsa."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--json",
            action="store_true",
            dest="as_json",
            help="Cetak hasil pemeliharaan dalam format JSON ringkas.",
        )

    def handle(self, *args, **options):
        summary = run_locked_verified_report_purge()

        if options["as_json"]:
            self.stdout.write(json.dumps(summary, ensure_ascii=False))
            return

        self.stdout.write(
            self.style.SUCCESS(
                f"[SIJARA-MAINTENANCE] Deletion ledger: {summary['deletion_ledger_status']} "
                f"(seq={summary['deletion_ledger_last_seq']}) | "
                f"Berkas ReportRun kedaluwarsa dihapus: {summary['purged_report_files']}"
            )
        )
