"""Tamper-Evident External Deletion Ledger & Manifest Reconciliation Command (SIJARA v0.8.2).

Fail-closed guarantees:
- Verifies external JSONL deletion ledger HMAC-SHA256, hash chain (prev_hash), monotonic sequence,
  and independently retained checkpoint (detecting tail truncation or stale/modified checkpoints).
- Verifies in-DB DeletionManifest SHA-256 integrity (rejects forged/dummy hashes like '0'*64).
- Supports --snapshot-timestamp to report post-snapshot deletions cleanly.
- Idempotent reconciliation inside transaction.atomic(); never deletes unrelated records.
"""
from __future__ import annotations

import datetime
import json
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.participants.models import ScreeningRecord
from apps.retention.crypto import sha256_hex
from apps.retention.deletion_ledger import (
    get_default_checkpoint_path,
    get_default_ledger_path,
    sync_deletion_manifests_to_ledger,
    verify_deletion_ledger,
)
from apps.retention.models import DeletionManifest, LifecycleEvent
from apps.screening.models import RiskIndicator, ScoringExecution, ScreeningResult


def _parse_iso_utc(raw: str) -> datetime.datetime:
    dt = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.UTC)
    return dt.astimezone(datetime.UTC)


def verify_db_deletion_manifests() -> dict:
    """Verify SHA-256 integrity of every in-DB DeletionManifest (fail-closed on any mismatch)."""
    screenings: set[str] = set()
    results: set[str] = set()
    risks: set[str] = set()
    checked = 0

    for dm in DeletionManifest.objects.all():
        pe = dm.purged_entities or {}
        expected_sha = sha256_hex(json.dumps(pe, sort_keys=True).encode("utf-8"))
        if dm.manifest_sha256 != expected_sha:
            raise ValidationError(
                f"Verifikasi integritas SHA-256 DeletionManifest {dm.manifest_code} gagal "
                f"(hash tidak cocok — menolak manifest tidak valid/dimodifikasi)."
            )
        checked += 1
        screenings.update(str(i) for i in pe.get("screenings", []))
        results.update(str(i) for i in pe.get("screening_results", []))
        risks.update(str(i) for i in pe.get("risk_indicators", []))

    return {
        "db_manifests_verified": checked,
        "screenings": screenings,
        "results": results,
        "risks": risks,
    }


class Command(BaseCommand):
    help = (
        "Rekonsiliasi deletion ledger eksternal (HMAC-SHA256 + checkpoint independen) & DeletionManifest "
        "secara fail-closed untuk mencegah reintroduksi data purged pasca restorasi backup."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--ledger-path",
            type=str,
            default="",
            help="Jalur berkas external deletion ledger JSONL (default: settings.DELETION_LEDGER_PATH).",
        )
        parser.add_argument(
            "--checkpoint-path",
            type=str,
            default="",
            help="Jalur berkas independent authenticated checkpoint JSON (default: settings.DELETION_LEDGER_CHECKPOINT_PATH).",
        )
        parser.add_argument(
            "--snapshot-timestamp",
            type=str,
            default="",
            help="Opsional: timestamp UTC ISO-8601 dari backup snapshot untuk identifikasi event pasca-snapshot.",
        )
        parser.add_argument(
            "--allow-missing-ledger",
            action="store_true",
            help="Hanya untuk lingkungan awal tanpa riwayat purge sama sekali (tetap memverifikasi DeletionManifest DB).",
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Hapus otomatis catatan yang terdeteksi muncul kembali dari backup (default: check-only / fail jika ada temuan).",
        )
        parser.add_argument(
            "--sync-ledger",
            action="store_true",
            help="Sinkronisasi idempoten DeletionManifest DB yang ter-commit ke external deletion ledger + checkpoint.",
        )
        parser.add_argument(
            "--json",
            action="store_true",
            dest="json_output",
            help="Tampilkan laporan rekonsiliasi dalam format JSON terstruktur.",
        )

    def handle(self, *args, **options):
        lpath = Path(options["ledger_path"]) if options["ledger_path"] else get_default_ledger_path()
        cpath = Path(options["checkpoint_path"]) if options["checkpoint_path"] else get_default_checkpoint_path()
        if options["sync_ledger"]:
            try:
                sres = sync_deletion_manifests_to_ledger(ledger_path=lpath, checkpoint_path=cpath)
            except ValidationError as exc:
                raise CommandError(f"[SYNC LEDGER ERROR] {'; '.join(exc.messages)}") from exc
            self.stdout.write(self.style.SUCCESS(f"[SYNC LEDGER OK] synced={sres['synced']}"))
            return

        snapshot_dt = None
        if options["snapshot_timestamp"]:
            try:
                snapshot_dt = _parse_iso_utc(options["snapshot_timestamp"])
            except Exception as exc:
                raise CommandError(f"Format --snapshot-timestamp tidak valid: {exc}") from exc

        # 1. Verify in-DB DeletionManifest SHA-256 integrity (fail-closed!)
        try:
            db_res = verify_db_deletion_manifests()
        except ValidationError as exc:
            raise CommandError(f"[RECONCILE INTEGRITY ERROR] {'; '.join(exc.messages)}") from exc

        purged_screenings: set[str] = set(db_res["screenings"])
        purged_results: set[str] = set(db_res["results"])
        purged_risks: set[str] = set(db_res["risks"])

        # 2. Verify external tamper-evident deletion ledger + independent checkpoint (fail-closed!)
        ledger_entries_examined = 0
        post_snapshot_entries = 0
        ledger_verified = False

        if lpath.exists() or not options["allow_missing_ledger"]:
            try:
                ledger_state = verify_deletion_ledger(
                    ledger_path=lpath,
                    checkpoint_path=cpath,
                    require_checkpoint=True,
                )
            except ValidationError as exc:
                raise CommandError(f"[RECONCILE LEDGER ERROR] {'; '.join(exc.messages)}") from exc

            ledger_verified = True
            for entry in ledger_state["entries"]:
                ledger_entries_examined += 1
                ent_dt = _parse_iso_utc(entry["timestamp_utc"])
                is_post_snapshot = snapshot_dt is None or ent_dt >= snapshot_dt
                if is_post_snapshot:
                    post_snapshot_entries += 1
                etype = entry["entity_type"].upper()
                rid = str(entry["record_id"])
                if etype == "SCREENING_RECORD":
                    purged_screenings.add(rid)
                elif etype == "SCREENING_RESULT":
                    purged_results.add(rid)
                elif etype == "RISK_INDICATOR":
                    purged_risks.add(rid)

        reintroduced_screenings = list(
            ScreeningRecord.objects.filter(id__in=purged_screenings).order_by("id").values_list("id", flat=True)
        )
        reintroduced_results = list(
            ScreeningResult.objects.filter(id__in=purged_results).order_by("id").values_list("id", flat=True)
        )
        reintroduced_risks = list(
            RiskIndicator.objects.filter(id__in=purged_risks).order_by("id").values_list("id", flat=True)
        )

        total_found = len(reintroduced_screenings) + len(reintroduced_results) + len(reintroduced_risks)
        report = {
            "ledger_verified": ledger_verified,
            "ledger_entries_examined": ledger_entries_examined,
            "post_snapshot_entries": post_snapshot_entries,
            "db_manifests_verified": db_res["db_manifests_verified"],
            "total_purged_ids_checked": len(purged_screenings) + len(purged_results) + len(purged_risks),
            "reintroduced_found": {
                "screenings": len(reintroduced_screenings),
                "results": len(reintroduced_results),
                "risks": len(reintroduced_risks),
            },
            "applied": False,
        }

        if total_found == 0:
            if options["json_output"]:
                self.stdout.write(json.dumps(report, indent=2))
            else:
                self.stdout.write(
                    self.style.SUCCESS(
                        f"[RECONCILE OK] 0 data purged muncul kembali "
                        f"(ledger_entries={ledger_entries_examined}, post_snapshot={post_snapshot_entries}, "
                        f"total_checked_ids={report['total_purged_ids_checked']})."
                    )
                )
            return

        if not options["apply"]:
            raise CommandError(
                f"[RECONCILE FAILED] Ditemukan {total_found} catatan purged muncul kembali "
                f"(screenings={len(reintroduced_screenings)}, results={len(reintroduced_results)}, "
                f"risks={len(reintroduced_risks)}). Jalankan dengan --apply pada staging terisolasi."
            )

        with transaction.atomic():
            RiskIndicator.objects.filter(id__in=reintroduced_risks).delete()
            RiskIndicator.objects.filter(screening_id__in=reintroduced_screenings).delete()
            ScreeningResult.objects.filter(id__in=reintroduced_results).delete()
            ScreeningResult.objects.filter(screening_id__in=reintroduced_screenings).delete()
            ScoringExecution.objects.filter(screening_id__in=reintroduced_screenings).delete()
            ScreeningRecord.objects.filter(id__in=reintroduced_screenings).delete()

            LifecycleEvent.objects.create(
                event_type="backup.reconciliation_applied",
                object_type="DeletionLedger",
                object_id="reconcile_deletions",
                summary=(
                    f"Rekonsiliasi pasca-restorasi memeriksa {ledger_entries_examined} entri ledger & menghapus "
                    f"{len(reintroduced_screenings)} skrining, {len(reintroduced_results)} hasil, "
                    f"{len(reintroduced_risks)} indikator risiko yang muncul kembali."
                ),
            )

        report["applied"] = True
        if options["json_output"]:
            self.stdout.write(json.dumps(report, indent=2))
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    f"[RECONCILE APPLIED] Memeriksa {ledger_entries_examined} entri ledger & menghapus reintroduksi: "
                    f"{len(reintroduced_screenings)} skrining, {len(reintroduced_results)} hasil, "
                    f"{len(reintroduced_risks)} indikator risiko."
                )
            )
