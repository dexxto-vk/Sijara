"""Management command to safely re-encrypt legacy/previous-key NIK tokens and update nik_hash in resumable batches."""
import json

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.audit.services import record_audit
from apps.participants.models import Participant
from apps.participants.security import decrypt_nik, encrypt_nik, hash_nik, is_current_key_version


def rotate_nik_keys_service(*, dry_run: bool = False, batch_size: int = 200, verify: bool = True) -> dict:
    """
    Idempotent, resumable, batch-transactional NIK key & pepper rotation service.
    Never modifies sijara_id or creates duplicate participants.
    """
    qs = Participant.objects.exclude(nik_encrypted="").order_by("id")
    total = qs.count()
    scanned = 0
    needed = 0
    rotated = 0
    verified = 0

    ids = list(qs.values_list("id", flat=True))
    for start in range(0, len(ids), max(1, batch_size)):
        chunk_ids = ids[start : start + max(1, batch_size)]
        with transaction.atomic():
            for p in Participant.objects.select_for_update().filter(id__in=chunk_ids).order_by("id"):
                scanned += 1
                plain = decrypt_nik(p.nik_encrypted)
                new_hash = hash_nik(plain)
                needs_update = (not is_current_key_version(p.nik_encrypted)) or (p.nik_hash != new_hash)
                if needs_update:
                    needed += 1
                    if not dry_run:
                        new_enc = encrypt_nik(plain)
                        if verify and decrypt_nik(new_enc) != plain:
                            raise ValueError(f"Verifikasi pasca-enkripsi NIK gagal untuk {p.sijara_id}.")
                        p.nik_encrypted = new_enc
                        p.nik_hash = new_hash
                        p.save(update_fields=["nik_encrypted", "nik_hash", "updated_at"])
                        rotated += 1
                if verify:
                    verified += 1

    if not dry_run:
        record_audit(
            actor=None,
            action="security.nik_key_rotated",
            summary=f"Rotasi kunci enkripsi NIK selesai ({rotated} dari {total} record diperbarui)",
            metadata={"total": total, "scanned": scanned, "rotated": rotated, "verified": verified},
        )
    return {
        "dry_run": dry_run,
        "total": total,
        "scanned": scanned,
        "needed": needed,
        "rotated": rotated,
        "verified": verified,
    }


class Command(BaseCommand):
    help = "Memigrasi/merotasi token NIK terenkripsi & nik_hash ke kunci AES-256-GCM/pepper terbaru secara idempoten."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Simulasikan tanpa menyimpan perubahan.")
        parser.add_argument("--batch-size", type=int, default=200, help="Ukuran batch transaksi (default: 200).")
        parser.add_argument("--no-verify", action="store_true", help="Lewati verifikasi dekripsi ulang per record.")
        parser.add_argument("--json", action="store_true", dest="as_json", help="Cetak ringkasan JSON.")

    def handle(self, *args, **options):
        res = rotate_nik_keys_service(
            dry_run=bool(options["dry_run"]),
            batch_size=int(options["batch_size"]),
            verify=not bool(options["no_verify"]),
        )
        if options["as_json"]:
            self.stdout.write(json.dumps(res, indent=2))
            return
        mode = "DRY-RUN" if res["dry_run"] else "SELESAI"
        self.stdout.write(
            self.style.SUCCESS(
                f"Rotasi kunci NIK ({mode}): {res['rotated']}/{res['needed']} perlu rotasi "
                f"(total dipindai={res['scanned']}, terverifikasi={res['verified']})."
            )
        )
