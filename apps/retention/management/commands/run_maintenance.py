"""Routine SIJARA maintenance command: expire old ReportRun files and verify deletion ledger integrity."""
import json

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from apps.retention.deletion_ledger import resolve_ledger_paths, verify_deletion_ledger
from apps.retention.models import DeletionManifest
from apps.retention.purge_services import purge_expired_report_run_files


class Command(BaseCommand):
    help = "Menjalankan pemeliharaan rutin SIJARA: hapus berkas fisik ReportRun kedaluwarsa & verifikasi deletion ledger."

    def add_arguments(self, parser):
        parser.add_argument(
            "--json",
            action="store_true",
            dest="as_json",
            help="Cetak hasil pemeliharaan dalam format JSON ringkas.",
        )

    def handle(self, *args, **options):
        report_res = purge_expired_report_run_files()

        ledger_path, checkpoint_path, used_legacy = resolve_ledger_paths()
        ledger_status = "not_initialized"
        ledger_seq = 0
        # Only RetentionBatch purges (batch__isnull=False) write to the external deletion ledger;
        # expired ReportRun file cleanup creates a batch=None DeletionManifest without touching the ledger.
        if ledger_path.exists() or DeletionManifest.objects.filter(batch__isnull=False).exists():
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
                raise CommandError(f"Verifikasi integritas deletion ledger gagal (fail-closed): {msg}") from exc

        summary = {
            "purged_report_files": report_res["purged_report_files"],
            "report_codes": report_res["report_codes"],
            "deletion_ledger_status": ledger_status,
            "deletion_ledger_last_seq": ledger_seq,
        }

        if options["as_json"]:
            self.stdout.write(json.dumps(summary, ensure_ascii=False))
            return

        self.stdout.write(
            self.style.SUCCESS(
                f"[SIJARA-MAINTENANCE] Berkas ReportRun kedaluwarsa dihapus: {summary['purged_report_files']} | "
                f"Deletion ledger: {ledger_status} (seq={ledger_seq})"
            )
        )
