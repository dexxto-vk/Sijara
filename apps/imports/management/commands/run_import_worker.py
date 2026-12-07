"""DB-backed background worker for large SIJARA import batches and periodic routine maintenance."""
import time

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import close_old_connections, connection

from apps.imports.services.jobs import process_next_import_job


class Command(BaseCommand):
    help = "Menjalankan worker latar belakang berbasis DB untuk antrean ImportJob dan pemeliharaan rutin terjadwal."

    def add_arguments(self, parser):
        parser.add_argument(
            "--once",
            action="store_true",
            help="Proses seluruh antrean yang tersedia saat ini lalu keluar (cocok untuk cron/test).",
        )
        parser.add_argument(
            "--poll-interval",
            type=float,
            default=2.0,
            help="Jeda polling dalam detik saat antrean kosong (default: 2.0).",
        )
        parser.add_argument(
            "--max-jobs",
            type=int,
            default=0,
            help="Batas maksimal job yang diproses sebelum berhenti (0 = tanpa batas).",
        )
        parser.add_argument(
            "--maintenance-interval",
            type=float,
            default=3600.0,
            help="Interval pemeliharaan rutin (detik) saat mode daemon (default: 3600; 0 untuk nonaktif).",
        )

    def handle(self, *args, **options):
        once = options["once"]
        poll_interval = max(0.2, float(options["poll_interval"]))
        max_jobs = int(options["max_jobs"])
        maint_interval = float(options["maintenance_interval"])
        last_maint = time.monotonic()
        processed = 0

        self.stdout.write(self.style.SUCCESS("[SIJARA-WORKER] Worker antrean impor aktif."))
        while True:
            if not connection.in_atomic_block:
                close_old_connections()
            job = process_next_import_job()
            if job is not None:
                processed += 1
                self.stdout.write(
                    f"[SIJARA-WORKER] {job.batch.batch_code} -> {job.status} "
                    f"(entitas={job.created_count}, baris={job.processed_rows}/{job.total_rows})"
                )
                if max_jobs > 0 and processed >= max_jobs:
                    break
                continue

            if not once and maint_interval > 0 and (time.monotonic() - last_maint) >= maint_interval:
                try:
                    call_command("run_maintenance")
                except Exception as exc:
                    self.stderr.write(f"[SIJARA-WORKER] Peringatan pemeliharaan rutin: {exc}")
                last_maint = time.monotonic()

            if once:
                break
            time.sleep(poll_interval)

        self.stdout.write(self.style.SUCCESS(f"[SIJARA-WORKER] Selesai ({processed} job diproses)."))
