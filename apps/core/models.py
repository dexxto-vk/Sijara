"""Concurrency-safe sequence model for SIJARA Participant IDs, Screening codes, and Import Batch codes."""
from django.db import IntegrityError, models, transaction


class IdSequence(models.Model):
    name = models.CharField(max_length=64, primary_key=True)
    last_value = models.PositiveBigIntegerField(default=0)

    class Meta:
        verbose_name = "Urutan ID"
        verbose_name_plural = "Urutan ID"

    @classmethod
    def next_value(cls, name: str, floor_value: int = 0) -> int:
        """Atomically allocate the next monotonic integer using row-level lock (select_for_update)."""
        with transaction.atomic():
            try:
                seq = cls.objects.select_for_update().get(name=name)
            except cls.DoesNotExist:
                try:
                    seq = cls.objects.create(name=name, last_value=floor_value)
                except IntegrityError:
                    seq = cls.objects.select_for_update().get(name=name)
            if seq.last_value < floor_value:
                seq.last_value = floor_value
            seq.last_value += 1
            seq.save(update_fields=["last_value"])
            return seq.last_value
