"""System-scheduled management command to purge expired ReportRun physical files via unified locked verify-before-delete."""
from django.core.management.base import BaseCommand

from apps.retention.management.commands.run_maintenance import run_locked_verified_report_purge


class Command(BaseCommand):
    help = (
        "Menghapus berkas fisik ReportRun yang melewati masa retensi (7 hari sensitif / 90 hari non-sensitif) "
        "dengan penguncian lintas-proses dan verifikasi integritas deletion ledger terlebih dahulu (fail-closed)."
    )

    def handle(self, *args, **options):
        res = run_locked_verified_report_purge()
        self.stdout.write(
            self.style.SUCCESS(
                f"[REPORT RETENTION] {res['purged_report_files']} berkas ReportRun kedaluwarsa dihapus "
                f"(manifest={res.get('manifest_code') or 'none'}, ledger={res['deletion_ledger_status']})."
            )
        )
