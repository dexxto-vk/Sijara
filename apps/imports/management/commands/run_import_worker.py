"""DB-backed background worker for large SIJARA import batches, stale-job recovery, and non-starving routine maintenance."""
import json
import time
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import close_old_connections, connection
from django.utils import timezone

from apps.imports.services.jobs import (
    DEFAULT_LEASE_SECONDS,
    default_worker_id,
    process_next_import_job,
    reclaim_stale_import_jobs,
)


def _worker_heartbeat_path() -> Path:
    base_dir = Path(getattr(settings, "DELETION_LEDGER_DIR", Path(settings.BASE_DIR) / "external_governance"))
    return base_dir / "worker_heartbeat.json"


def _write_worker_heartbeat(*, worker_id: str, processed: int, state: str) -> None:
    try:
        hb_path = _worker_heartbeat_path()
        hb_path.parent.mkdir(parents=True, exist_ok=True)
        hb_path.write_text(
            json.dumps(
                {
                    "worker_id": worker_id,
                    "state": state,
                    "processed_jobs": processed,
                    "heartbeat_at_utc": timezone.now().isoformat(),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    except OSError:
        pass


class Command(BaseCommand):
    help = (
        "Menjalankan worker latar belakang berbasis DB untuk antrean ImportJob (staging & commit), "
        "pemulihan stale lease, dan pemeliharaan rutin terjadwal tanpa starvation."
    )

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
            "--lease-seconds",
            type=int,
            default=DEFAULT_LEASE_SECONDS,
            help=f"Durasi lease job dalam detik sebelum dianggap stale (default: {DEFAULT_LEASE_SECONDS}).",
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
        lease_seconds = int(options["lease_seconds"])
        maint_interval = float(options["maintenance_interval"])
        worker_id = default_worker_id()
        last_maint = time.monotonic()
        processed = 0

        self.stdout.write(self.style.SUCCESS(f"[SIJARA-WORKER] Worker antrean impor aktif ({worker_id})."))
        _write_worker_heartbeat(worker_id=worker_id, processed=processed, state="active")

        while True:
            if not connection.in_atomic_block:
                close_old_connections()

            # Check maintenance schedule on EVERY iteration BEFORE continuing so busy queues NEVER starve maintenance!
            if not once and maint_interval > 0 and (time.monotonic() - last_maint) >= maint_interval:
                try:
                    call_command("run_maintenance")
                except Exception as exc:
                    self.stderr.write(f"[SIJARA-WORKER] Peringatan pemeliharaan rutin: {exc}")
                last_maint = time.monotonic()

            reclaim_stale_import_jobs()
            job = process_next_import_job(worker_id=worker_id, lease_seconds=lease_seconds)
            if job is not None:
                processed += 1
                _write_worker_heartbeat(worker_id=worker_id, processed=processed, state="processing")
                self.stdout.write(
                    f"[SIJARA-WORKER] {job.batch.batch_code} [{job.job_type}] -> {job.status} "
                    f"(entitas={job.created_count}, baris={job.processed_rows}/{job.total_rows})"
                )
                if max_jobs > 0 and processed >= max_jobs:
                    break
                continue

            _write_worker_heartbeat(worker_id=worker_id, processed=processed, state="idle")
            if once:
                break
            time.sleep(poll_interval)

        _write_worker_heartbeat(worker_id=worker_id, processed=processed, state="stopped")
        self.stdout.write(self.style.SUCCESS(f"[SIJARA-WORKER] Selesai ({processed} job diproses)."))
