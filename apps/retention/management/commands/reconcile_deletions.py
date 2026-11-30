"""Automated DeletionManifest reconciliation command for backup restoration & DR verification.

Prevents previously permanently purged ScreeningRecord, ScreeningResult, and RiskIndicator records
from silently reappearing when restoring an older backup snapshot.
"""
from __future__ import annotations

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.participants.models import ScreeningRecord
from apps.retention.models import DeletionManifest, LifecycleEvent
from apps.screening.models import RiskIndicator, ScoringExecution, ScreeningResult


class Command(BaseCommand):
    help = "Rekonsiliasi DeletionManifest otomatis untuk mencegah reintroduksi data yang telah di-purge pasca restorasi backup."

    def add_arguments(self, parser):
        parser.add_argument(
            "--manifest-file",
            type=str,
            default="",
            help="Opsional: jalur berkas JSON manifest penghapusan eksternal (jika restorasi memakai snapshot lebih lama dari purge terbaru).",
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Hapus otomatis catatan yang terdeteksi muncul kembali dari backup (default: mode pemeriksaan saja / fail jika ada temuan).",
        )
        parser.add_argument(
            "--export-manifests",
            type=str,
            default="",
            help="Ekspor seluruh DeletionManifest aktif ke berkas JSON non-sensitif sebelum melakukan restorasi.",
        )

    def handle(self, *args, **options):
        export_path = options["export_manifests"]
        if export_path:
            payload = []
            for dm in DeletionManifest.objects.all():
                payload.append({
                    "manifest_code": dm.manifest_code,
                    "manifest_sha256": dm.manifest_sha256,
                    "purged_entities": dm.purged_entities,
                    "created_at": dm.created_at.isoformat(),
                })
            out = Path(export_path)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps({"manifests": payload}, indent=2), encoding="utf-8")
            self.stdout.write(self.style.SUCCESS(f"Berhasil mengekspor {len(payload)} DeletionManifest ke {out}"))
            return

        purged_screenings: set[str] = set()
        purged_results: set[str] = set()
        purged_risks: set[str] = set()

        for dm in DeletionManifest.objects.all():
            pe = dm.purged_entities or {}
            purged_screenings.update(str(i) for i in pe.get("screenings", []))
            purged_results.update(str(i) for i in pe.get("screening_results", []))
            purged_risks.update(str(i) for i in pe.get("risk_indicators", []))

        ext_file = options["manifest_file"]
        if ext_file:
            p = Path(ext_file)
            if not p.exists():
                raise CommandError(f"Berkas manifest eksternal tidak ditemukan: {p}")
            data = json.loads(p.read_text(encoding="utf-8"))
            for item in data.get("manifests", []):
                pe = item.get("purged_entities", {})
                purged_screenings.update(str(i) for i in pe.get("screenings", []))
                purged_results.update(str(i) for i in pe.get("screening_results", []))
                purged_risks.update(str(i) for i in pe.get("risk_indicators", []))

        reintroduced_screenings = list(
            ScreeningRecord.objects.filter(id__in=purged_screenings).values_list("id", flat=True)
        )
        reintroduced_results = list(
            ScreeningResult.objects.filter(id__in=purged_results).values_list("id", flat=True)
        )
        reintroduced_risks = list(
            RiskIndicator.objects.filter(id__in=purged_risks).values_list("id", flat=True)
        )

        total_found = len(reintroduced_screenings) + len(reintroduced_results) + len(reintroduced_risks)
        if total_found == 0:
            self.stdout.write(
                self.style.SUCCESS(
                    f"[RECONCILE OK] 0 data purged muncul kembali "
                    f"(memeriksa {len(purged_screenings)} ID skrining pada DeletionManifest)."
                )
            )
            return

        if not options["apply"]:
            raise CommandError(
                f"[RECONCILE FAILED] Ditemukan {total_found} catatan yang seharusnya sudah di-purge muncul kembali "
                f"(screenings={len(reintroduced_screenings)}, results={len(reintroduced_results)}, risks={len(reintroduced_risks)}). "
                "Jalankan dengan --apply pada staging terisolasi untuk menghapus reintroduksi tersebut."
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
                object_type="DeletionManifest",
                object_id="reconcile_deletions",
                summary=(
                    f"Rekonsiliasi pasca-restorasi menghapus {len(reintroduced_screenings)} skrining, "
                    f"{len(reintroduced_results)} hasil, dan {len(reintroduced_risks)} indikator risiko yang muncul kembali."
                ),
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"[RECONCILE APPLIED] Berhasil menghapus reintroduksi: "
                f"{len(reintroduced_screenings)} skrining, {len(reintroduced_results)} hasil, {len(reintroduced_risks)} indikator risiko."
            )
        )
