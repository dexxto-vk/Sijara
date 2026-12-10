"""Import batch cancellation and dependency-checked atomic rollback."""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.audit.services import record_audit
from apps.cases.models import FollowUpCase
from apps.imports.models import ImportBatch, ImportBatchEffect, ImportRow
from apps.participants.models import Enrollment, Participant, ScreeningRecord, TargetMember, TargetSet
from apps.schools.models import School
from apps.screening.models import RiskIndicator, ScoringExecution, ScreeningResult


@transaction.atomic
def cancel_import_batch(*, actor, batch: ImportBatch) -> ImportBatch:
    locked = ImportBatch.objects.select_for_update().get(pk=batch.pk)
    if locked.is_closed:
        raise ValidationError(f"Batch berstatus {locked.get_status_display()} tidak dapat dibatalkan.")
    batch.status = ImportBatch.Status.CANCELLED
    batch.save(update_fields=["status"])
    record_audit(
        actor=actor,
        action="import.cancelled",
        object_type="ImportBatch",
        object_id=batch.id,
        summary=f"Membatalkan staging {batch.batch_code}",
    )
    return batch


@transaction.atomic
def rollback_import_batch(*, actor, batch: ImportBatch, reason: str = "") -> int:
    """Automatic dependency-checked atomic rollback using ImportBatchEffect (row-locked against concurrent rollback)."""
    locked = ImportBatch.objects.select_for_update().get(pk=batch.pk)
    if locked.status != ImportBatch.Status.COMMITTED:
        raise ValidationError("Hanya batch berstatus Tersimpan yang dapat di-rollback.")

    protected = batch.rows.filter(has_dependent_records=True).count()
    if protected > 0:
        raise ValidationError(
            f"Rollback diblokir: {protected} baris pada {batch.batch_code} sudah memiliki catatan tindak lanjut/klinis terkait."
        )

    effects = list(batch.effects.filter(reverted=False).order_by("-created_at"))
    batch_screening_ids = {
        e.object_id for e in effects if e.effect_type == ImportBatchEffect.EffectType.CREATE_SCREENING
    }
    batch_target_member_ids = {
        e.object_id for e in effects if e.effect_type == ImportBatchEffect.EffectType.CREATE_TARGET_MEMBER
    }
    batch_participant_ids = {
        e.object_id for e in effects if e.effect_type == ImportBatchEffect.EffectType.CREATE_PARTICIPANT
    }

    # Pre-check real DB dependencies before mutating anything
    if batch_screening_ids and FollowUpCase.objects.filter(source_screening_id__in=batch_screening_ids).exists():
        raise ValidationError(
            f"Rollback diblokir: catatan skrining pada {batch.batch_code} sudah memiliki kasus tindak lanjut (FollowUpCase) terkait."
        )

    if batch_participant_ids:
        if FollowUpCase.objects.filter(participant_id__in=batch_participant_ids).exists():
            raise ValidationError(
                f"Rollback diblokir: peserta pada {batch.batch_code} sudah memiliki kasus tindak lanjut (FollowUpCase) terkait."
            )
        if ScreeningRecord.objects.filter(participant_id__in=batch_participant_ids).exclude(
            id__in=batch_screening_ids
        ).exists():
            raise ValidationError(
                f"Rollback diblokir: peserta pada {batch.batch_code} sudah memiliki catatan skrining lain di luar batch ini."
            )
        if TargetMember.objects.filter(participant_id__in=batch_participant_ids).exclude(
            id__in=batch_target_member_ids
        ).exists():
            raise ValidationError(
                f"Rollback diblokir: peserta pada {batch.batch_code} sudah memiliki target sasaran lain di luar batch ini."
            )

    reverted = 0
    order_priority = {
        ImportBatchEffect.EffectType.CREATE_SCREENING: 1,
        ImportBatchEffect.EffectType.CREATE_TARGET_MEMBER: 2,
        ImportBatchEffect.EffectType.CREATE_TARGET_SET: 3,
        ImportBatchEffect.EffectType.UPDATE_TARGET_SET: 4,
        ImportBatchEffect.EffectType.CREATE_ENROLLMENT: 5,
        ImportBatchEffect.EffectType.CREATE_PARTICIPANT: 6,
        ImportBatchEffect.EffectType.UPDATE_PARTICIPANT: 7,
        ImportBatchEffect.EffectType.CREATE_SCHOOL: 8,
        ImportBatchEffect.EffectType.UPDATE_SCHOOL: 9,
    }
    effects.sort(key=lambda e: order_priority.get(e.effect_type, 99))

    # Bulk-delete created screenings & child PROTECT-ed scoring rows first
    if batch_screening_ids:
        ImportRow.objects.filter(created_screening_id__in=batch_screening_ids).update(created_screening=None)
        RiskIndicator.objects.filter(screening_id__in=batch_screening_ids).delete()
        ScoringExecution.objects.filter(screening_id__in=batch_screening_ids).delete()
        ScreeningResult.objects.filter(screening_id__in=batch_screening_ids).delete()
        deleted_scr, _ = ScreeningRecord.objects.filter(id__in=batch_screening_ids).delete()
        reverted += deleted_scr

    if batch_target_member_ids:
        deleted_tm, _ = TargetMember.objects.filter(id__in=batch_target_member_ids).delete()
        reverted += deleted_tm

    created_enrollment_ids = {
        e.object_id for e in effects if e.effect_type == ImportBatchEffect.EffectType.CREATE_ENROLLMENT
    }

    for eff in effects:
        snap = eff.before_snapshot or {}
        if eff.effect_type in {
            ImportBatchEffect.EffectType.CREATE_SCREENING,
            ImportBatchEffect.EffectType.CREATE_TARGET_MEMBER,
            ImportBatchEffect.EffectType.CREATE_ENROLLMENT,
            ImportBatchEffect.EffectType.CREATE_PARTICIPANT,
        }:
            continue
        elif eff.effect_type == ImportBatchEffect.EffectType.CREATE_TARGET_SET:
            ts = TargetSet.objects.filter(id=eff.object_id).first()
            if ts and not ts.members.exists():
                ts.delete()
                reverted += 1
        elif eff.effect_type == ImportBatchEffect.EffectType.UPDATE_TARGET_SET:
            ts = TargetSet.objects.filter(id=eff.object_id).first()
            if ts:
                ts.target_count = snap.get("target_count")
                ts.source_info = snap.get("source_info", "")
                ts.mode = snap.get("mode", ts.mode)
                ts.save()
                reverted += 1
        elif eff.effect_type == ImportBatchEffect.EffectType.UPDATE_PARTICIPANT:
            p = Participant.objects.filter(id=eff.object_id).first()
            if p:
                p.full_name = snap.get("full_name", p.full_name)
                p.nik_encrypted = snap.get("nik_encrypted", "")
                p.nik_hash = snap.get("nik_hash")
                p.nik_status = snap.get("nik_status", Participant.NikStatus.TIDAK_ADA)
                p.nisn = snap.get("nisn")
                p.address_text = snap.get("address_text", "")
                p.kelurahan = snap.get("kelurahan", "")
                p.kecamatan = snap.get("kecamatan", "")
                p.phone = snap.get("phone", "")
                p.save()
                reverted += 1
        elif eff.effect_type == ImportBatchEffect.EffectType.CREATE_SCHOOL:
            sch = School.objects.filter(id=eff.object_id).first()
            if sch and not sch.enrollments.exists() and not sch.screening_records.exists():
                sch.delete()
                reverted += 1
        elif eff.effect_type == ImportBatchEffect.EffectType.UPDATE_SCHOOL:
            sch = School.objects.filter(id=eff.object_id).first()
            if sch:
                for k, v in snap.items():
                    setattr(sch, k, v)
                sch.save()
                reverted += 1

    if created_enrollment_ids:
        deleted_enr, _ = Enrollment.objects.filter(id__in=created_enrollment_ids).delete()
        reverted += deleted_enr

    if batch_participant_ids:
        ImportRow.objects.filter(created_participant_id__in=batch_participant_ids).update(created_participant=None)
        deleted_p, _ = Participant.objects.filter(id__in=batch_participant_ids).delete()
        reverted += deleted_p

    batch.effects.filter(id__in=[e.id for e in effects]).update(reverted=True)
    batch.rows.filter(state=ImportRow.State.COMMITTED).update(state=ImportRow.State.ROLLED_BACK)
    batch.status = ImportBatch.Status.ROLLED_BACK
    batch.rollback_reason = (reason or "").strip() or "Koreksi batch oleh petugas"
    batch.rolled_back_by = actor
    batch.rolled_back_at = timezone.now()
    batch.save(update_fields=["status", "rollback_reason", "rolled_back_by", "rolled_back_at"])
    record_audit(
        actor=actor,
        action="import.rolled_back",
        object_type="ImportBatch",
        object_id=batch.id,
        summary=f"Rollback {batch.batch_code} ({reverted} efek dibatalkan): {batch.rollback_reason}",
    )
    return reverted
