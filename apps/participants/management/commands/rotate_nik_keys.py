"""Management command to safely re-encrypt legacy/previous-key NIK tokens and update nik_hash."""
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.audit.services import record_audit
from apps.participants.models import Participant
from apps.participants.security import decrypt_nik, encrypt_nik, hash_nik, is_current_key_version


class Command(BaseCommand):
    help = "Memigrasi/merotasi token NIK terenkripsi ke kunci AES-256-GCM terbaru tanpa kehilangan data."

    def handle(self, *args, **options):
        rotated = 0
        with transaction.atomic():
            for p in Participant.objects.exclude(nik_encrypted=""):
                plain = decrypt_nik(p.nik_encrypted)
                new_hash = hash_nik(plain)
                if not is_current_key_version(p.nik_encrypted) or p.nik_hash != new_hash:
                    p.nik_encrypted = encrypt_nik(plain)
                    p.nik_hash = new_hash
                    p.save(update_fields=["nik_encrypted", "nik_hash", "updated_at"])
                    rotated += 1
            record_audit(
                actor=None,
                action="security.nik_key_rotated",
                summary=f"Rotasi kunci enkripsi NIK selesai ({rotated} record diperbarui)",
            )
        self.stdout.write(self.style.SUCCESS(f"Rotasi kunci NIK selesai: {rotated} record diperbarui."))
