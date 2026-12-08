"""Tamper-Evident External Deletion Ledger, Attachment Integrity & Manifest Reconciliation Command (SIJARA v0.8.3).

Fail-closed guarantees:
- Verifies external JSONL deletion ledger HMAC-SHA256, hash chain (prev_hash), monotonic sequence,
  zero unresolved PURGE_INTENT entries, and independently retained checkpoint (detecting tail
  truncation or stale/modified checkpoints).
- Supports --verify-only so restore.sh can verify ledger & checkpoint BEFORE mutating any target DB or storage.
- Hardens --allow-missing-ledger so it CANNOT bypass existing checkpoints, existing ledger files,
  or in-DB DeletionManifest / purge.completed records.
- Supports --verify-attachments to verify every active CaseDocument file exists inside PRIVATE_STORAGE_ROOT
  and matches its recorded SHA-256 hash.
- Transparently handles legacy v0.8.2 default ledger paths and supports --migrate-legacy-ledger.
"""
from __future__ import annotations

import datetime
import json
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.documentation.models import CaseDocument
from apps.documentation.services import verify_stored_case_document
from apps.participants.models import ScreeningRecord
from apps.retention.crypto import sha256_hex
from apps.retention.deletion_ledger import (
    EVENT_RETENTION_PURGE,
    migrate_legacy_ledger_to_external,
    resolve_ledger_paths,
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


def verify_active_attachments(private_storage_root: Path) -> dict:
    """
    Verify every active CaseDocument in DB points to an existing file inside private_storage_root
    with zero path traversal, AES-256-GCM tag authentication (including previous-key support),
    anti-downgrade protection, and exact plaintext SHA-256 match (fail-closed).
    Supports both SIJARA_DOC_V1 encrypted documents and authentic legacy pre-v0.9.0 plaintext files.
    """
    root = private_storage_root.resolve()
    checked = 0
    encrypted_count = 0
    legacy_plaintext_count = 0
    for doc in CaseDocument.objects.all().order_by("id"):
        res = verify_stored_case_document(doc, private_storage_root=root)
        checked += 1
        if res["is_encrypted"]:
            encrypted_count += 1
        else:
            legacy_plaintext_count += 1
    # P09-07: Also cross-check active ArchiveRecord rows against ARCHIVE_ROOT (with legacy fallback)
    from apps.retention.archive_services import resolve_archive_file_path
    from apps.retention.crypto import sha256_hex
    from apps.retention.models import ArchiveRecord

    archives_verified = 0
    for arc in ArchiveRecord.objects.all().order_by("id"):
        if not arc.stored_relative_path:
            continue
        arc_path = resolve_archive_file_path(arc.stored_relative_path)
        if not arc_path.is_file():
            raise ValidationError(
                f"Verifikasi arsip gagal (fail-closed): berkas ArchiveRecord {arc.archive_code} "
                f"tidak ditemukan di disk ({arc.stored_relative_path})."
            )
        if arc.encrypted_sha256:
            actual_sha = sha256_hex(arc_path.read_bytes())
            if actual_sha != arc.encrypted_sha256:
                raise ValidationError(
                    f"Verifikasi arsip gagal (fail-closed): checksum SHA-256 ArchiveRecord {arc.archive_code} tidak cocok."
                )
        archives_verified += 1

    return {
        "attachments_verified": checked,
        "encrypted_attachments_verified": encrypted_count,
        "legacy_plaintext_attachments_verified": legacy_plaintext_count,
        "archives_verified": archives_verified,
        "private_storage_root": str(root),
    }


class Command(BaseCommand):
    help = (
        "Rekonsiliasi deletion ledger eksternal (HMAC-SHA256 + checkpoint independen), integritas lampiran, "
        "& DeletionManifest secara fail-closed untuk mencegah reintroduksi data purged pasca restorasi backup."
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
            help="Hanya diizinkan jika tidak ada ledger, tidak ada checkpoint, dan tidak ada riwayat purge sama sekali.",
        )
        parser.add_argument(
            "--verify-only",
            action="store_true",
            help="Verifikasi kelengkapan & integritas ledger + checkpoint sebelum restore menyentuh DB/storage tujuan.",
        )
        parser.add_argument(
            "--verify-attachments",
            action="store_true",
            help="Verifikasi setiap lampiran aktif CaseDocument ada di storage dan cocok SHA-256.",
        )
        parser.add_argument(
            "--private-storage-root",
            type=str,
            default="",
            help="Override direktori PRIVATE_STORAGE_ROOT (mis. direktori staging terisolasi) untuk --verify-attachments.",
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Hapus otomatis catatan yang terdeteksi muncul kembali dari backup (default: check-only).",
        )
        parser.add_argument(
            "--sync-ledger",
            action="store_true",
            help="Sinkronisasi idempoten DeletionManifest DB & resolusi PURGE_INTENT ke external deletion ledger + checkpoint.",
        )
        parser.add_argument(
            "--migrate-legacy-ledger",
            action="store_true",
            help="Migrasi aman ledger & checkpoint legacy v0.8.2 dari dalam PRIVATE_STORAGE_ROOT ke lokasi eksternal baru.",
        )
        parser.add_argument(
            "--json",
            action="store_true",
            dest="json_output",
            help="Tampilkan laporan rekonsiliasi dalam format JSON terstruktur.",
        )

    def handle(self, *args, **options):
        explicit_l = Path(options["ledger_path"]) if options["ledger_path"] else None
        explicit_c = Path(options["checkpoint_path"]) if options["checkpoint_path"] else None
        lpath, cpath, used_legacy = resolve_ledger_paths(ledger_path=explicit_l, checkpoint_path=explicit_c)

        if options["migrate_legacy_ledger"]:
            try:
                mres = migrate_legacy_ledger_to_external()
            except ValidationError as exc:
                raise CommandError(f"[MIGRATE LEDGER ERROR] {'; '.join(exc.messages)}") from exc
            if options["json_output"]:
                self.stdout.write(json.dumps(mres, indent=2))
            else:
                self.stdout.write(self.style.SUCCESS(f"[MIGRATE LEDGER OK] {mres}"))
            return

        if options["sync_ledger"]:
            try:
                sres = sync_deletion_manifests_to_ledger(ledger_path=lpath, checkpoint_path=cpath)
            except ValidationError as exc:
                raise CommandError(f"[SYNC LEDGER ERROR] {'; '.join(exc.messages)}") from exc
            if options["json_output"]:
                self.stdout.write(json.dumps(sres, indent=2))
            else:
                self.stdout.write(self.style.SUCCESS(f"[SYNC LEDGER OK] synced={sres['synced']}"))
            return

        # Pre-write verify-only mode (runs BEFORE restore mutates target DB or PRIVATE_STORAGE_ROOT)
        if options["verify_only"]:
            if options["allow_missing_ledger"] and not lpath.exists():
                if cpath.exists():
                    raise CommandError(
                        "[RECONCILE LEDGER ERROR] --allow-missing-ledger ditolak: checkpoint independen ditemukan "
                        f"({cpath}), membuktikan riwayat penghapusan pernah ada namun ledger hilang (fail-closed)."
                    )
                report = {
                    "verified_only": True,
                    "ledger_verified": False,
                    "empty_ledger_allowed": True,
                    "ledger_path": str(lpath),
                    "checkpoint_path": str(cpath),
                }
                if options["json_output"]:
                    self.stdout.write(json.dumps(report, indent=2))
                else:
                    self.stdout.write(self.style.SUCCESS("[VERIFY ONLY OK] Tidak ada riwayat ledger maupun checkpoint."))
                return

            try:
                lstate = verify_deletion_ledger(
                    ledger_path=lpath,
                    checkpoint_path=cpath,
                    require_checkpoint=True,
                    fail_on_unresolved_intents=True,
                )
            except ValidationError as exc:
                raise CommandError(f"[RECONCILE LEDGER ERROR] {'; '.join(exc.messages)}") from exc

            report = {
                "verified_only": True,
                "ledger_verified": True,
                "entry_count": lstate["entry_count"],
                "last_seq": lstate["last_seq"],
                "used_legacy_path": used_legacy,
                "ledger_path": lstate["ledger_path"],
                "checkpoint_path": lstate["checkpoint_path"],
            }
            if options["json_output"]:
                self.stdout.write(json.dumps(report, indent=2))
            else:
                self.stdout.write(
                    self.style.SUCCESS(
                        f"[VERIFY ONLY OK] Ledger & checkpoint terverifikasi (entries={lstate['entry_count']}, last_seq={lstate['last_seq']})."
                    )
                )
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

        if options["allow_missing_ledger"] and not lpath.exists():
            # Hardened fail-closed check: empty/missing ledger option CANNOT bypass existing history!
            if cpath.exists():
                raise CommandError(
                    "[RECONCILE LEDGER ERROR] --allow-missing-ledger ditolak: checkpoint independen ada "
                    f"({cpath}) sementara berkas ledger hilang."
                )
            if db_res["db_manifests_verified"] > 0 or LifecycleEvent.objects.filter(event_type="purge.completed").exists():
                raise CommandError(
                    "[RECONCILE LEDGER ERROR] --allow-missing-ledger ditolak: database memiliki riwayat purge "
                    "(DeletionManifest/LifecycleEvent) sehingga ledger eksternal wajib ada dan terverifikasi."
                )
        else:
            try:
                ledger_state = verify_deletion_ledger(
                    ledger_path=lpath,
                    checkpoint_path=cpath,
                    require_checkpoint=True,
                    fail_on_unresolved_intents=True,
                )
            except ValidationError as exc:
                raise CommandError(f"[RECONCILE LEDGER ERROR] {'; '.join(exc.messages)}") from exc

            ledger_verified = True
            for entry in ledger_state["entries"]:
                ledger_entries_examined += 1
                if str(entry["event_type"]).upper() != EVENT_RETENTION_PURGE:
                    continue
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
        report: dict = {
            "ledger_verified": ledger_verified,
            "used_legacy_path": used_legacy,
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

        if total_found > 0:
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

        # 3. Optional DB-to-attachment relation & SHA-256 verification (used by restore.sh in isolated staging)
        if options["verify_attachments"]:
            priv_root = (
                Path(options["private_storage_root"])
                if options["private_storage_root"]
                else Path(settings.PRIVATE_STORAGE_ROOT)
            )
            try:
                att_res = verify_active_attachments(priv_root)
            except ValidationError as exc:
                raise CommandError(f"[RECONCILE ATTACHMENT ERROR] {'; '.join(exc.messages)}") from exc
            report["attachments_verified"] = att_res["attachments_verified"]

        if options["json_output"]:
            self.stdout.write(json.dumps(report, indent=2))
        elif report["applied"]:
            self.stdout.write(
                self.style.SUCCESS(
                    f"[RECONCILE APPLIED] Memeriksa {ledger_entries_examined} entri ledger & menghapus reintroduksi: "
                    f"{len(reintroduced_screenings)} skrining, {len(reintroduced_results)} hasil, "
                    f"{len(reintroduced_risks)} indikator risiko."
                )
            )
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    f"[RECONCILE OK] 0 data purged muncul kembali "
                    f"(ledger_entries={ledger_entries_examined}, post_snapshot={post_snapshot_entries}, "
                    f"total_checked_ids={report['total_purged_ids_checked']})."
                )
            )
