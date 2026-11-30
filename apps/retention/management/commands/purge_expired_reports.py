"""System-scheduled management command to purge expired ReportRun physical files independently of NAKES UI."""
from django.core.management.base import BaseCommand

from apps.retention.purge_services import purge_expired_report_run_files


class Command(BaseCommand):
    help = "Menghapus berkas fisik ReportRun yang melewati masa retensi (7 hari sensitif / 90 hari non-sensitif) tanpa menghapus metadata."

    def handle(self, *args, **options):
        res = purge_expired_report_run_files(actor=None)
        self.stdout.write(
            self.style.SUCCESS(
                f"[REPORT RETENTION] {res['purged_report_files']} berkas ReportRun kedaluwarsa dihapus "
                f"(manifest={res['manifest_code'] or 'none'})."
            )
        )
