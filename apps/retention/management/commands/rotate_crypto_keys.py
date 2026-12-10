"""Unified idempotent cryptographic key rotation orchestrator for SIJARA (reuses rotate_nik_keys without duplication)."""
import json
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.mfa import rotate_mfa_device_key
from apps.accounts.models import MFADevice
from apps.audit.services import record_audit
from apps.documentation.models import CaseDocument
from apps.documentation.services import (
    parse_document_envelope_key_id,
    rotate_document_envelope,
    verify_stored_case_document,
)
from apps.participants.management.commands.rotate_nik_keys import rotate_nik_keys_service
from apps.retention.archive_services import resolve_archive_file_path
from apps.retention.backup_crypto import decrypt_and_verify_backup_package, rotate_backup_envelope
from apps.retention.crypto import rotate_archive_envelope
from apps.retention.deletion_ledger import resolve_ledger_paths, verify_deletion_ledger
from apps.retention.models import ArchiveRecord, LifecycleEvent


def _rotate_mfa(*, dry_run: bool, batch_size: int) -> dict:
    ids = list(MFADevice.objects.exclude(secret_encrypted="").order_by("id").values_list("id", flat=True))
    rotated = 0
    for start in range(0, len(ids), max(1, batch_size)):
        with transaction.atomic():
            for dev in MFADevice.objects.select_for_update().filter(id__in=ids[start : start + max(1, batch_size)]):
                if rotate_mfa_device_key(dev, dry_run=dry_run):
                    rotated += 1
    return {"total": len(ids), "rotated": rotated, "dry_run": dry_run}


def _rotate_case_documents(*, dry_run: bool, batch_size: int) -> dict:
    active_kid = (getattr(settings, "ARCHIVE_ENCRYPTION_KEY_ID", "ak1") or "ak1").strip()
    root = Path(settings.PRIVATE_STORAGE_ROOT).resolve()
    ids = list(CaseDocument.objects.order_by("id").values_list("id", flat=True))
    rotated = 0
    for start in range(0, len(ids), max(1, batch_size)):
        with transaction.atomic():
            for doc in CaseDocument.objects.select_for_update().filter(id__in=ids[start : start + max(1, batch_size)]):
                ver = verify_stored_case_document(doc, private_storage_root=root)
                cur_kid = parse_document_envelope_key_id(ver["raw_bytes"])
                needs = (not ver["is_encrypted"]) or (cur_kid != active_kid) or (not doc.is_encrypted)
                if not needs:
                    continue
                if dry_run:
                    rotated += 1
                    continue
                new_env, new_kid, new_stored_sha, plain_sha = rotate_document_envelope(
                    ver["raw_bytes"],
                    expected_plaintext_sha256=doc.sha256_hash,
                )
                target = (root / doc.stored_relative_path).resolve()
                target.write_bytes(new_env)
                doc.is_encrypted = True
                doc.encryption_key_id = new_kid
                doc.stored_sha256_hash = new_stored_sha
                if not doc.sha256_hash:
                    doc.sha256_hash = plain_sha
                doc.save(update_fields=["is_encrypted", "encryption_key_id", "stored_sha256_hash", "sha256_hash"])
                verify_stored_case_document(doc, private_storage_root=root)
                rotated += 1
    return {"total": len(ids), "rotated": rotated, "dry_run": dry_run}


def _rotate_archives(*, dry_run: bool, batch_size: int) -> dict:
    active_kid = (getattr(settings, "ARCHIVE_ENCRYPTION_KEY_ID", "ak1") or "ak1").strip()
    ids = list(ArchiveRecord.objects.order_by("id").values_list("id", flat=True))
    rotated = 0
    for start in range(0, len(ids), max(1, batch_size)):
        with transaction.atomic():
            for arc in ArchiveRecord.objects.select_for_update().filter(id__in=ids[start : start + max(1, batch_size)]):
                if arc.encryption_key_id == active_kid:
                    continue
                abs_path = resolve_archive_file_path(arc.stored_relative_path)
                if not abs_path.exists():
                    raise ValidationError(f"Berkas arsip hilang saat rotasi: {arc.archive_code}")
                old_env = abs_path.read_bytes()
                if dry_run:
                    rotated += 1
                    continue
                new_env, new_kid, new_enc_sha = rotate_archive_envelope(
                    old_env, expected_encrypted_sha256=arc.encrypted_sha256
                )
                abs_path.write_bytes(new_env)
                old_kid = arc.encryption_key_id
                arc.encryption_key_id = new_kid
                arc.encrypted_sha256 = new_enc_sha
                arc.save(update_fields=["encryption_key_id", "encrypted_sha256"])
                LifecycleEvent.objects.create(
                    event_type="archive.key_rotated",
                    object_type="ArchiveRecord",
                    object_id=str(arc.id),
                    summary=f"Rotasi kunci arsip {arc.archive_code}: {old_kid} -> {new_kid}",
                )
                rotated += 1
    return {"total": len(ids), "rotated": rotated, "dry_run": dry_run}


def _rotate_backups(*, backup_dir: Path | None, dry_run: bool) -> dict:
    if backup_dir is None or not backup_dir.exists():
        return {"total": 0, "rotated": 0, "dry_run": dry_run}
    active_kid = (getattr(settings, "BACKUP_ENCRYPTION_KEY_ID", "bk1") or "bk1").strip()
    packages = sorted(backup_dir.glob("*.sijara.bkp.enc"))
    rotated = 0
    for pkg in packages:
        man = pkg.with_name(pkg.name.replace(".sijara.bkp.enc", ".manifest.json"))
        if not man.exists():
            continue
        manifest = json.loads(man.read_text(encoding="utf-8"))
        if manifest.get("encryption_key_id") == active_kid:
            continue
        decrypt_and_verify_backup_package(package_path=pkg, manifest_path=man)
        if dry_run:
            rotated += 1
            continue
        new_env, new_kid, new_enc_sha = rotate_backup_envelope(
            pkg.read_bytes(),
            expected_encrypted_sha256=manifest.get("encrypted_package_sha256", ""),
        )
        pkg.write_bytes(new_env)
        manifest["encryption_key_id"] = new_kid
        manifest["encrypted_package_sha256"] = new_enc_sha
        manifest["encrypted_package_bytes"] = len(new_env)
        man.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
        decrypt_and_verify_backup_package(package_path=pkg, manifest_path=man)
        rotated += 1
    return {"total": len(packages), "rotated": rotated, "dry_run": dry_run}


def _verify_ledger_rotation() -> dict:
    lpath, cpath, _ = resolve_ledger_paths()
    if not lpath.exists() and not cpath.exists():
        return {"status": "not_initialized", "last_seq": 0}
    ver = verify_deletion_ledger(ledger_path=lpath, checkpoint_path=cpath, require_checkpoint=True)
    return {"status": "verified", "last_seq": ver["last_seq"], "entries": ver["entries_verified"]}


class Command(BaseCommand):
    help = (
        "Orkestrasi rotasi kunci kriptografi SIJARA secara bertahap, idempoten, dan terverifikasi "
        "(NIK/pepper, MFA, CaseDocument, ArchiveRecord, backup historis, & verifikasi deletion ledger)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--scope",
            choices=["all", "nik", "mfa", "documents", "archives", "backups", "ledger"],
            default="all",
            help="Domain kunci yang dirotasi (default: all).",
        )
        parser.add_argument("--dry-run", action="store_true", help="Pratinjau jumlah record tanpa menulis perubahan.")
        parser.add_argument("--batch-size", type=int, default=200, help="Ukuran batch transaksi per commit.")
        parser.add_argument("--backup-dir", type=Path, default=None, help="Direktori paket backup historis .sijara.bkp.enc.")
        parser.add_argument("--json", action="store_true", dest="as_json", help="Cetak hasil rotasi dalam format JSON.")

    def handle(self, *args, **options):
        scope = options["scope"]
        dry_run = bool(options["dry_run"])
        batch_size = int(options["batch_size"])
        backup_dir = options["backup_dir"]

        report: dict = {"scope": scope, "dry_run": dry_run, "results": {}}
        try:
            if scope in {"all", "nik"}:
                report["results"]["nik"] = rotate_nik_keys_service(dry_run=dry_run, batch_size=batch_size, verify=True)
            if scope in {"all", "mfa"}:
                report["results"]["mfa"] = _rotate_mfa(dry_run=dry_run, batch_size=batch_size)
            if scope in {"all", "documents"}:
                report["results"]["documents"] = _rotate_case_documents(dry_run=dry_run, batch_size=batch_size)
            if scope in {"all", "archives"}:
                report["results"]["archives"] = _rotate_archives(dry_run=dry_run, batch_size=batch_size)
            if scope in {"all", "backups"}:
                report["results"]["backups"] = _rotate_backups(backup_dir=backup_dir, dry_run=dry_run)
            if scope in {"all", "ledger"}:
                report["results"]["ledger"] = _verify_ledger_rotation()
        except ValidationError as exc:
            msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            raise CommandError(f"[ROTATE-KEYS ERROR] {msg}") from exc

        if not dry_run:
            record_audit(
                actor=None,
                action="security.crypto_keys_rotated",
                summary=f"Orkestrasi rotasi kunci kriptografi selesai (scope={scope})",
                metadata={"scope": scope, "results": report["results"]},
            )

        if options["as_json"]:
            self.stdout.write(json.dumps(report, indent=2))
            return
        self.stdout.write(self.style.SUCCESS(f"[ROTATE-KEYS OK] {json.dumps(report['results'])}"))
