"""Bulk-optimized atomic commit engine using IdSequence.next_range, bulk_create, bulk scoring, and summary AuditLog."""
import datetime
import hashlib
import json
import uuid
from collections.abc import Callable

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.audit.services import record_audit
from apps.core.models import IdSequence
from apps.imports.models import ImportBatch, ImportBatchEffect, ImportRow
from apps.participants.models import (
    Enrollment,
    Participant,
    ReportingPeriod,
    ScreeningRecord,
    TargetMember,
    TargetSet,
)
from apps.participants.normalizers import (
    compute_age_and_bnba_range,
    evaluate_clinical_age_eligibility,
    normalize_name,
    parse_flexible_date,
)
from apps.participants.security import all_nik_hashes, decrypt_nik
from apps.participants.services import update_participant_profile
from apps.schools.models import School, SchoolAlias, normalize_school_name
from apps.screening.models import Instrument, RiskIndicator, ScoringExecution, ScreeningResult
from apps.screening.services import (
    assert_algorithm_authorized_for_scoring,
    evaluate_answers_against_rules,
    get_active_algorithm,
    get_algorithm_age_bounds,
)


def _allocate_unique_codes(
    *,
    seq_name: str,
    prefix: str,
    count: int,
    model_cls,
    field_name: str,
    floor_value: int,
) -> list[str]:
    """Allocate `count` unique formatted codes using IdSequence.next_range with minimal locking."""
    if count <= 0:
        return []
    allocated: list[str] = []
    remaining = count
    while remaining > 0:
        nums = IdSequence.next_range(seq_name, remaining, floor_value=floor_value)
        candidates = [f"{prefix}{n:05d}" for n in nums]
        taken = set(
            model_cls.objects.filter(**{f"{field_name}__in": candidates}).values_list(field_name, flat=True)
        )
        free = [c for c in candidates if c not in taken]
        allocated.extend(free)
        remaining = count - len(allocated)
    return allocated


@transaction.atomic
def commit_import_batch(
    *,
    actor,
    batch: ImportBatch,
    override_duplicate: bool = False,
    override_reason: str = "",
    allow_processing_status: bool = False,
    supplemental_indicators_approved: bool = False,
    progress_callback: Callable[[int, int], None] | None = None,
) -> int:
    """
    Atomically commit a validated ImportBatch using preloaded lookups, IdSequence.next_range,
    bulk_create/bulk_update, batch clinical scoring, and a single summary AuditLog.
    """
    batch = ImportBatch.objects.select_for_update().get(pk=batch.pk)
    allowed_statuses = {ImportBatch.Status.VALIDATED}
    if allow_processing_status:
        allowed_statuses.add(ImportBatch.Status.PROCESSING)

    if batch.status in {
        ImportBatch.Status.COMMITTED,
        ImportBatch.Status.CANCELLED,
        ImportBatch.Status.ROLLED_BACK,
        ImportBatch.Status.FAILED,
    }:
        raise ValidationError(f"Batch berstatus {batch.get_status_display()} tidak dapat disimpan.")
    if batch.status not in allowed_statuses:
        raise ValidationError("Hanya batch berstatus Tervalidasi yang dapat disimpan.")

    rows = list(batch.rows.select_related("candidate_participant").order_by("row_number"))
    unresolved = sum(
        1
        for r in rows
        if r.state == ImportRow.State.NEEDS_REVIEW and r.review_decision == ImportRow.ReviewDecision.PENDING
    )
    if unresolved > 0:
        raise ValidationError(f"Masih ada {unresolved} baris NEEDS_REVIEW yang belum diputuskan.")

    # Explicit idempotency guard
    if batch.duplicate_of_batch_code:
        if not override_duplicate or not (override_reason or "").strip():
            raise ValidationError(
                f"Berkas identik sudah tersimpan pada {batch.duplicate_of_batch_code}. "
                "Centang konfirmasi override dan isi alasan jika memang perlu impor ulang."
            )
        batch.duplicate_override_reason = override_reason.strip()
        record_audit(
            actor=actor,
            action="import.duplicate_override",
            object_type="ImportBatch",
            object_id=batch.id,
            summary=(
                f"Override impor ulang identik {batch.batch_code} "
                f"(duplikat {batch.duplicate_of_batch_code}): {batch.duplicate_override_reason}"
            ),
        )

    today = timezone.localdate()
    default_period = batch.period or ReportingPeriod.objects.filter(is_active=True).first()
    if not default_period:
        default_period, _ = ReportingPeriod.objects.get_or_create(
            code=f"{today.year}-Y",
            defaults={
                "year": today.year,
                "label": f"Tahun {today.year}",
                "start_date": datetime.date(today.year, 1, 1),
                "end_date": datetime.date(today.year, 12, 31),
            },
        )

    total_rows = len(rows)
    safe_actor = actor if getattr(actor, "is_authenticated", False) else None
    schools_by_id = {str(s.id): s for s in School.objects.all()}

    effects_to_create: list[ImportBatchEffect] = []
    rows_to_update: list[ImportRow] = []
    created_count = 0
    created_participants_count = 0
    updated_participants_count = 0
    created_screenings_count = 0

    def _report_progress(done: int) -> None:
        if progress_callback is not None:
            progress_callback(done, total_rows)

    # --- DATASET 1: SCHOOLS ---
    if batch.dataset_type == ImportBatch.DatasetType.SCHOOLS:
        for idx, row in enumerate(rows, start=1):
            nd = row.normalized_data
            if row.state == ImportRow.State.ERROR or (
                row.state == ImportRow.State.NEEDS_REVIEW and row.review_decision == ImportRow.ReviewDecision.SKIP
            ):
                if row.state == ImportRow.State.NEEDS_REVIEW:
                    row.state = ImportRow.State.DUPLICATE_SKIPPED
                    rows_to_update.append(row)
                continue

            if nd.get("existing_school_id") and (
                row.state == ImportRow.State.VALID or row.review_decision == ImportRow.ReviewDecision.MERGE_EXISTING
            ):
                sch = schools_by_id.get(str(nd["existing_school_id"])) or School.objects.get(id=nd["existing_school_id"])
                before = {
                    "address": sch.address,
                    "kelurahan": sch.kelurahan,
                    "kecamatan": sch.kecamatan,
                    "pic_name": sch.pic_name,
                    "contact_info": sch.contact_info,
                    "npsn": sch.npsn,
                }
                if nd.get("npsn") and not sch.npsn:
                    sch.npsn = nd["npsn"]
                if nd.get("address") and not sch.address:
                    sch.address = nd["address"]
                if nd.get("kelurahan") and not sch.kelurahan:
                    sch.kelurahan = nd["kelurahan"]
                if nd.get("pic_name") and not sch.pic_name:
                    sch.pic_name = nd["pic_name"]
                if nd.get("contact_info") and not sch.contact_info:
                    sch.contact_info = nd["contact_info"]
                sch.save()
                if nd.get("school_name") and normalize_school_name(nd["school_name"]) != normalize_school_name(sch.name):
                    SchoolAlias.objects.get_or_create(
                        normalized_alias=normalize_school_name(nd["school_name"]),
                        defaults={"school": sch, "alias_name": nd["school_name"]},
                    )
                effects_to_create.append(
                    ImportBatchEffect(
                        batch=batch,
                        row=row,
                        effect_type=ImportBatchEffect.EffectType.UPDATE_SCHOOL,
                        object_id=sch.id,
                        before_snapshot=before,
                    )
                )
            else:
                sch = School.objects.create(
                    name=nd["school_name"],
                    npsn=nd.get("npsn"),
                    level=nd.get("level") or "SMP",
                    address=nd.get("address") or "",
                    kelurahan=nd.get("kelurahan") or "",
                    kecamatan=nd.get("kecamatan") or "Cilandak",
                    pic_name=nd.get("pic_name") or "",
                    contact_info=nd.get("contact_info") or "",
                )
                schools_by_id[str(sch.id)] = sch
                effects_to_create.append(
                    ImportBatchEffect(
                        batch=batch,
                        row=row,
                        effect_type=ImportBatchEffect.EffectType.CREATE_SCHOOL,
                        object_id=sch.id,
                    )
                )
            row.state = ImportRow.State.COMMITTED
            rows_to_update.append(row)
            created_count += 1
            if idx % 100 == 0:
                _report_progress(idx)

    # --- DATASET 2: AGGREGATE TARGETS ---
    elif batch.dataset_type == ImportBatch.DatasetType.AGGREGATE_TARGETS:
        for idx, row in enumerate(rows, start=1):
            if row.state != ImportRow.State.VALID:
                continue
            nd = row.normalized_data
            school = schools_by_id[str(nd["school_id"])]
            existing_ts = TargetSet.objects.filter(
                school=school,
                period=default_period,
                instrument_code=batch.instrument_code or "MMYS_10_18",
                grade=nd.get("grade"),
            ).first()
            if existing_ts:
                before = {
                    "target_count": existing_ts.target_count,
                    "source_info": existing_ts.source_info,
                    "mode": existing_ts.mode,
                }
                existing_ts.mode = TargetSet.Mode.AGGREGATE
                existing_ts.target_count = nd["target_count"]
                existing_ts.source_info = f"Import {batch.batch_code}"
                existing_ts.save()
                effects_to_create.append(
                    ImportBatchEffect(
                        batch=batch,
                        row=row,
                        effect_type=ImportBatchEffect.EffectType.UPDATE_TARGET_SET,
                        object_id=existing_ts.id,
                        before_snapshot=before,
                    )
                )
            else:
                ts = TargetSet.objects.create(
                    school=school,
                    period=default_period,
                    instrument_code=batch.instrument_code or "MMYS_10_18",
                    grade=nd.get("grade"),
                    mode=TargetSet.Mode.AGGREGATE,
                    target_count=nd["target_count"],
                    source_info=f"Import {batch.batch_code}",
                    created_by=safe_actor,
                )
                effects_to_create.append(
                    ImportBatchEffect(
                        batch=batch,
                        row=row,
                        effect_type=ImportBatchEffect.EffectType.CREATE_TARGET_SET,
                        object_id=ts.id,
                    )
                )
            row.state = ImportRow.State.COMMITTED
            rows_to_update.append(row)
            created_count += 1
            if idx % 100 == 0:
                _report_progress(idx)

    # --- DATASETS 3, 4, 5: PARTICIPANTS, INDIVIDUAL_TARGETS, SCREENING_RESULTS (BULK FAST-PATH) ---
    else:
        # Step 1: Preload any existing Participants matching current OR rotated nik_hash in the batch
        all_nik_hashes_set: set[str] = set()
        for row in rows:
            nd = row.normalized_data
            if nd.get("nik_hash"):
                all_nik_hashes_set.add(nd["nik_hash"])
            if nd.get("nik_encrypted"):
                for h in all_nik_hashes(decrypt_nik(nd["nik_encrypted"])):
                    all_nik_hashes_set.add(h)
        participants_by_nik_hash: dict[str, Participant] = (
            {p.nik_hash: p for p in Participant.objects.filter(nik_hash__in=all_nik_hashes_set)}
            if all_nik_hashes_set
            else {}
        )

        # Step 2: Classify every row into create-new, reuse/merge-existing, or skip
        plan_new_participants: list[tuple[ImportRow, dict, str | None]] = []
        row_target_participant: dict[uuid.UUID, Participant] = {}
        active_rows: list[ImportRow] = []

        # Track in-batch dedup for rows sharing the same nik_hash (first creates, later rows reuse it)
        pending_new_by_nik_hash: dict[str, Participant] = {}

        for row in rows:
            nd = row.normalized_data
            if row.state == ImportRow.State.NEEDS_REVIEW and row.review_decision == ImportRow.ReviewDecision.SKIP:
                row.state = ImportRow.State.DUPLICATE_SKIPPED
                rows_to_update.append(row)
                continue

            should_create_new = (row.state == ImportRow.State.VALID and row.candidate_participant is None) or (
                row.state == ImportRow.State.NEEDS_REVIEW
                and row.review_decision == ImportRow.ReviewDecision.CREATE_NEW
            )
            should_merge_or_use = (row.state == ImportRow.State.VALID and row.candidate_participant is not None) or (
                row.state == ImportRow.State.NEEDS_REVIEW
                and row.review_decision == ImportRow.ReviewDecision.MERGE_EXISTING
            )

            if not should_create_new and not should_merge_or_use:
                continue

            nik_plain = decrypt_nik(nd["nik_encrypted"]) if nd.get("nik_encrypted") else None
            nik_hash_val = nd.get("nik_hash")

            if should_create_new:
                existing_hit = (
                    pending_new_by_nik_hash.get(nik_hash_val)
                    or (participants_by_nik_hash.get(nik_hash_val) if nik_hash_val else None)
                )
                if existing_hit is not None:
                    row_target_participant[row.id] = existing_hit
                    active_rows.append(row)
                else:
                    # Instantiate Participant in memory now (sijara_id assigned via single IdSequence.next_range below)
                    dob, _ = parse_flexible_date(nd.get("dob"))
                    p = Participant(
                        id=uuid.uuid4(),
                        full_name=nd["full_name"].strip(),
                        normalized_name=normalize_name(nd["full_name"]),
                        nisn=(nd.get("nisn") or "").strip() or None,
                        dob=dob,
                        age_years=nd.get("age_years"),
                        sex=nd.get("sex") or None,
                        address_text=(nd.get("address_text") or "").strip(),
                        kelurahan=(nd.get("kelurahan") or "").strip(),
                        kecamatan=(nd.get("kecamatan") or "").strip(),
                        phone=(nd.get("phone") or "").strip(),
                        source_type=Participant.SourceType.IMPORT,
                        source_batch_code=batch.batch_code,
                        created_by=safe_actor,
                    )
                    p.set_nik(nik_plain)
                    if p.nik_hash:
                        pending_new_by_nik_hash[p.nik_hash] = p
                    plan_new_participants.append((row, nd, nik_plain))
                    row_target_participant[row.id] = p
                    active_rows.append(row)
            else:
                target_p = row.candidate_participant
                if target_p is None:
                    continue
                needs_enrich = (
                    (nik_plain and target_p.nik_status == Participant.NikStatus.TIDAK_ADA)
                    or (nd.get("address_text") and not target_p.address_text)
                )
                if needs_enrich:
                    before = {
                        "full_name": target_p.full_name,
                        "nik_encrypted": target_p.nik_encrypted,
                        "nik_hash": target_p.nik_hash,
                        "nik_status": target_p.nik_status,
                        "nisn": target_p.nisn,
                        "address_text": target_p.address_text,
                        "kelurahan": target_p.kelurahan,
                        "kecamatan": target_p.kecamatan,
                        "phone": target_p.phone,
                    }
                    update_participant_profile(
                        actor=actor,
                        participant=target_p,
                        full_name=target_p.full_name,
                        nik_plain=nik_plain if target_p.nik_status == Participant.NikStatus.TIDAK_ADA else None,
                        nisn=target_p.nisn or nd.get("nisn"),
                        dob=target_p.dob,
                        age_years=target_p.age_years or nd.get("age_years"),
                        sex=target_p.sex or nd.get("sex"),
                        address_text=target_p.address_text or nd.get("address_text") or "",
                        kelurahan=target_p.kelurahan or nd.get("kelurahan") or "",
                        kecamatan=target_p.kecamatan or nd.get("kecamatan") or "",
                        phone=target_p.phone or nd.get("phone") or "",
                    )
                    updated_participants_count += 1
                    effects_to_create.append(
                        ImportBatchEffect(
                            batch=batch,
                            row=row,
                            effect_type=ImportBatchEffect.EffectType.UPDATE_PARTICIPANT,
                            object_id=target_p.id,
                            before_snapshot=before,
                        )
                    )
                row_target_participant[row.id] = target_p
                active_rows.append(row)

        # Step 3: Allocate ALL new Participant SIJARA IDs in ONE IdSequence.next_range call & bulk_create
        if plan_new_participants:
            p_codes = _allocate_unique_codes(
                seq_name="participant_sijara_id",
                prefix="SIJARA-",
                count=len(plan_new_participants),
                model_cls=Participant,
                field_name="sijara_id",
                floor_value=Participant.objects.count(),
            )
            new_participants: list[Participant] = []
            new_enrollments: list[Enrollment] = []
            for code, (row, nd, _) in zip(p_codes, plan_new_participants, strict=True):
                p = row_target_participant[row.id]
                p.sijara_id = code
                new_participants.append(p)
                school = schools_by_id[str(nd["school_id"])]
                enr = Enrollment(
                    id=uuid.uuid4(),
                    participant=p,
                    school=school,
                    grade=nd.get("grade"),
                    school_year="2026/2027",
                    valid_from=today,
                    status=Enrollment.Status.ACTIVE,
                    is_current=True,
                )
                new_enrollments.append(enr)
                row.created_participant = p
                effects_to_create.append(
                    ImportBatchEffect(
                        batch=batch,
                        row=row,
                        effect_type=ImportBatchEffect.EffectType.CREATE_PARTICIPANT,
                        object_id=p.id,
                    )
                )
                effects_to_create.append(
                    ImportBatchEffect(
                        batch=batch,
                        row=row,
                        effect_type=ImportBatchEffect.EffectType.CREATE_ENROLLMENT,
                        object_id=enr.id,
                    )
                )

            Participant.objects.bulk_create(new_participants, batch_size=500)
            Enrollment.objects.bulk_create(new_enrollments, batch_size=500)
            created_participants_count = len(new_participants)
            created_count += created_participants_count

        _report_progress(min(total_rows, max(1, total_rows // 2)))

        # Step 4A: Bulk create ScreeningRecords + bulk auto-scoring when dataset_type == SCREENING_RESULTS
        if batch.dataset_type == ImportBatch.DatasetType.SCREENING_RESULTS and active_rows:
            yr = today.year
            scr_codes = _allocate_unique_codes(
                seq_name=f"screening_code_{yr}",
                prefix=f"SCR-{yr}-",
                count=len(active_rows),
                model_cls=ScreeningRecord,
                field_name="screening_code",
                floor_value=ScreeningRecord.objects.count(),
            )
            now_ts = timezone.now()
            instrument_code = batch.instrument_code or "MMYS_10_18"
            active_algo = get_active_algorithm(instrument_code)
            if active_algo is not None:
                active_algo = assert_algorithm_authorized_for_scoring(
                    algo=active_algo,
                    instrument_code=instrument_code,
                )
            instrument_obj = (
                active_algo.instrument
                if active_algo is not None
                else Instrument.objects.filter(code=instrument_code).first()
            )
            if active_algo is not None:
                inst_min_age, inst_max_age = get_algorithm_age_bounds(active_algo, instrument_obj)
            else:
                inst_min_age = instrument_obj.min_age if instrument_obj else 7
                inst_max_age = instrument_obj.max_age if instrument_obj else 18

            new_screenings: list[ScreeningRecord] = []
            new_results: list[ScreeningResult] = []
            new_risks: list[RiskIndicator] = []
            new_executions: list[ScoringExecution] = []
            authorized_safety_codes: list[str] = []
            unauthorized_safety_codes: list[str] = []

            for code, row in zip(scr_codes, active_rows, strict=True):
                nd = row.normalized_data
                target_p = row_target_participant[row.id]
                school = schools_by_id[str(nd["school_id"])]
                scr_date, _ = parse_flexible_date(nd.get("screening_date"))
                eff_scr_date = scr_date or today
                age_info = compute_age_and_bnba_range(target_p.dob, eff_scr_date, school, target_p.age_years)
                consent_status = nd.get("consent_status") or ScreeningRecord.ConsentStatus.UNKNOWN
                if consent_status not in ScreeningRecord.ConsentStatus.values:
                    consent_status = ScreeningRecord.ConsentStatus.UNKNOWN

                is_declined = consent_status == ScreeningRecord.ConsentStatus.DECLINED
                consent_ts = (
                    now_ts
                    if consent_status
                    in {ScreeningRecord.ConsentStatus.OBTAINED, ScreeningRecord.ConsentStatus.DECLINED}
                    else None
                )
                raw_responses = {} if is_declined else (nd.get("raw_responses") or {})

                respondent_type = nd.get("respondent_type") or ScreeningRecord.RespondentType.UNSPECIFIED
                if respondent_type not in ScreeningRecord.RespondentType.values:
                    respondent_type = ScreeningRecord.RespondentType.UNSPECIFIED
                screening_purpose = nd.get("screening_purpose") or ScreeningRecord.ScreeningPurpose.ANNUAL_ROUTINE
                if screening_purpose not in ScreeningRecord.ScreeningPurpose.values:
                    screening_purpose = ScreeningRecord.ScreeningPurpose.ANNUAL_ROUTINE

                age_elig = evaluate_clinical_age_eligibility(
                    dob=target_p.dob,
                    screening_date=eff_scr_date,
                    min_age=inst_min_age,
                    max_age=inst_max_age,
                    explicit_age=target_p.age_years,
                    respondent_type=respondent_type,
                )

                initial_ver_status = (
                    ScreeningRecord.VerificationStatus.VERIFIED
                    if is_declined
                    else (
                        ScreeningRecord.VerificationStatus.NEEDS_REVIEW
                        if (consent_status != ScreeningRecord.ConsentStatus.OBTAINED or not age_elig["eligible"])
                        else ScreeningRecord.VerificationStatus.PENDING
                    )
                )

                scr = ScreeningRecord(
                    id=uuid.uuid4(),
                    screening_code=code,
                    participant=target_p,
                    school=school,
                    period=default_period,
                    screening_date=eff_scr_date,
                    instrument_code=instrument_code,
                    instrument_version=active_algo.version_number if active_algo else "v1.0",
                    raw_responses=raw_responses,
                    consent_status=consent_status,
                    consent_source=(
                        f"Import {batch.batch_code}"
                        if consent_status != ScreeningRecord.ConsentStatus.UNKNOWN
                        else ""
                    ),
                    consent_timestamp=consent_ts,
                    consent_recorded_by=(
                        safe_actor if consent_status != ScreeningRecord.ConsentStatus.UNKNOWN else None
                    ),
                    respondent_type=respondent_type,
                    respondent_relationship=(nd.get("respondent_relationship") or "")[:64],
                    screening_purpose=screening_purpose,
                    rescreening_reason=(nd.get("rescreening_reason") or "")[:255],
                    supplemental_indicators_approved=bool(supplemental_indicators_approved),
                    bnba_age_range=age_info["bnba_age_range"],
                    age_estimated=age_info["age_estimated"],
                    source=ScreeningRecord.Source.IMPORT,
                    import_batch_code=batch.batch_code,
                    verification_status=initial_ver_status,
                    created_by=safe_actor,
                )

                # Deterministic in-memory clinical scoring ONLY when algorithm is authorized, consent == OBTAINED, AND age is eligible
                if (
                    active_algo is not None
                    and raw_responses
                    and consent_status == ScreeningRecord.ConsentStatus.OBTAINED
                    and age_elig["eligible"]
                ):
                    evaluated = evaluate_answers_against_rules(raw_responses, active_algo.scoring_rules)
                    supp_authorized = bool(
                        active_algo.supplemental_module_approved and scr.supplemental_indicators_approved
                    )
                    effective_flags = evaluated["flags"] if supp_authorized else []
                    eff_supp_status = evaluated["supplemental_completion_status"]
                    if (
                        not supp_authorized
                        and eff_supp_status != ScreeningResult.SupplementalCompletionStatus.NOT_RECORDED
                    ):
                        eff_supp_status = ScreeningResult.SupplementalCompletionStatus.NOT_AUTHORIZED

                    checksum = hashlib.sha256(
                        json.dumps(
                            {
                                "a": evaluated["anxiety_category"],
                                "d": evaluated["depression_category"],
                                "c": evaluated["completion_status"],
                                "f": sorted(f["question_code"] for f in effective_flags),
                            },
                            sort_keys=True,
                        ).encode("utf-8")
                    ).hexdigest()

                    res = ScreeningResult(
                        id=uuid.uuid4(),
                        screening=scr,
                        instrument_version=active_algo.version_number,
                        algorithm_version=active_algo,
                        normalized_answers=evaluated["normalized_answers"],
                        anxiety_category=evaluated["anxiety_category"],
                        depression_category=evaluated["depression_category"],
                        completion_status=evaluated["completion_status"],
                        supplemental_completion_status=eff_supp_status,
                        explanation=evaluated["explanation"],
                        processing_status="PROCESSED",
                        is_latest=True,
                    )
                    new_results.append(res)

                    for flg in effective_flags:
                        new_risks.append(
                            RiskIndicator(
                                id=uuid.uuid4(),
                                screening=scr,
                                result=res,
                                algorithm_version=active_algo,
                                question_code=flg["question_code"],
                                original_response=flg["original_response"],
                                normalized_response=flg["normalized_response"],
                                risk_category=flg["risk_category"],
                                priority_status=flg["priority_status"],
                            )
                        )

                    # P09-03 + Opus F2: Always preserve internal safety escalation to PJ Keswa for critical
                    # Q8-Q11 'Ya' responses during bulk import — BOTH when supplemental_authorized is True
                    # (IMMEDIATE_SAFETY_REVIEW) AND when it is False (manual safety review).
                    if any(f["question_code"] in {"q8", "q9", "q10", "q11"} for f in evaluated["flags"]):
                        if supp_authorized:
                            authorized_safety_codes.append(scr.screening_code)
                        else:
                            unauthorized_safety_codes.append(scr.screening_code)

                    scr.verification_status = (
                        ScreeningRecord.VerificationStatus.VERIFIED
                        if evaluated["completion_status"] == ScreeningResult.CompletionStatus.COMPLETE
                        else ScreeningRecord.VerificationStatus.NEEDS_REVIEW
                    )
                    new_executions.append(
                        ScoringExecution(
                            id=uuid.uuid4(),
                            screening=scr,
                            algorithm_version=active_algo,
                            executed_by=safe_actor,
                            execution_source=ScreeningRecord.Source.IMPORT,
                            processing_status="SUCCESS",
                            result_checksum=checksum,
                        )
                    )

                new_screenings.append(scr)
                row.created_screening = scr
                effects_to_create.append(
                    ImportBatchEffect(
                        batch=batch,
                        row=row,
                        effect_type=ImportBatchEffect.EffectType.CREATE_SCREENING,
                        object_id=scr.id,
                    )
                )
                if not row.created_participant_id:
                    created_count += 1

            ScreeningRecord.objects.bulk_create(new_screenings, batch_size=500)
            if new_results:
                ScreeningResult.objects.bulk_create(new_results, batch_size=500)
            if new_risks:
                RiskIndicator.objects.bulk_create(new_risks, batch_size=500)
            if new_executions:
                ScoringExecution.objects.bulk_create(new_executions, batch_size=500)
            if authorized_safety_codes or unauthorized_safety_codes:
                from apps.accounts.models import User
                from apps.notifications.models import Notification
                from apps.notifications.services import notify_role

                # Never truncate critical Q8-Q11 screening codes (respecting Notification.message 300-char cap);
                # chunk into 5-code notifications so PJ Keswa can identify every single flagged record in the batch.
                chunk_size = 5
                for is_auth_group, code_list in (
                    (True, authorized_safety_codes),
                    (False, unauthorized_safety_codes),
                ):
                    if not code_list:
                        continue
                    total_alerts = len(code_list)
                    chunks = [code_list[i : i + chunk_size] for i in range(0, total_alerts, chunk_size)]
                    total_chunks = len(chunks)
                    for idx, chunk in enumerate(chunks, start=1):
                        part_label = f" ({idx}/{total_chunks})" if total_chunks > 1 else ""
                        codes_text = ", ".join(chunk)
                        if is_auth_group:
                            title = f"Indikator Keselamatan Segera Q8-Q11 ({batch.batch_code}){part_label}"
                            msg = (
                                f"Q8-Q11 prioritas segera pada {total_alerts} skrining impor {batch.batch_code}"
                                f"{part_label}: {codes_text}. Mohon tindak lanjut klinis segera sesuai SOP."
                            )
                        else:
                            title = f"Peninjauan Keselamatan Manual ({batch.batch_code}){part_label}"
                            msg = (
                                f"Q8-Q11 'Ya' pada {total_alerts} skrining impor {batch.batch_code} "
                                f"(modul Q7-Q11 belum disetujui){part_label}: {codes_text}. "
                                "Mohon tinjau langsung sesuai SOP."
                            )
                        notify_role(
                            role=User.Role.PJ_KESWA,
                            category=Notification.Category.CASE_REVIEW_REQUIRED,
                            title=title,
                            message=msg,
                            action_url="/skrining/hasil/",
                        )
            created_screenings_count = len(new_screenings)

        # Step 4B: Individual Targets
        elif batch.dataset_type == ImportBatch.DatasetType.INDIVIDUAL_TARGETS and active_rows:
            ts_by_school: dict[str, TargetSet] = {}
            for row in active_rows:
                nd = row.normalized_data
                sid_str = str(nd["school_id"])
                school = schools_by_id[sid_str]
                ts = ts_by_school.get(sid_str)
                if ts is None:
                    ts, ts_created = TargetSet.objects.get_or_create(
                        school=school,
                        period=default_period,
                        instrument_code=batch.instrument_code or "MMYS_10_18",
                        grade=None,
                        defaults={
                            "mode": TargetSet.Mode.INDIVIDUAL,
                            "created_by": safe_actor,
                            "source_info": f"Import {batch.batch_code}",
                        },
                    )
                    ts_by_school[sid_str] = ts
                    if ts_created:
                        effects_to_create.append(
                            ImportBatchEffect(
                                batch=batch,
                                row=row,
                                effect_type=ImportBatchEffect.EffectType.CREATE_TARGET_SET,
                                object_id=ts.id,
                            )
                        )
                target_p = row_target_participant[row.id]
                tm, tm_created = TargetMember.objects.get_or_create(
                    target_set=ts,
                    participant=target_p,
                    defaults={"grade": nd.get("grade")},
                )
                if tm_created:
                    effects_to_create.append(
                        ImportBatchEffect(
                            batch=batch,
                            row=row,
                            effect_type=ImportBatchEffect.EffectType.CREATE_TARGET_MEMBER,
                            object_id=tm.id,
                        )
                    )
                    if not row.created_participant_id:
                        created_count += 1

        for row in active_rows:
            row.state = ImportRow.State.COMMITTED
            rows_to_update.append(row)

    # Persist all effects and ImportRow updates in bulk
    if effects_to_create:
        ImportBatchEffect.objects.bulk_create(effects_to_create, batch_size=500)
    if rows_to_update:
        ImportRow.objects.bulk_update(
            rows_to_update,
            ["created_participant", "created_screening", "state"],
            batch_size=500,
        )

    batch.status = ImportBatch.Status.COMMITTED
    batch.committed_at = timezone.now()
    batch.save(update_fields=["status", "committed_at", "duplicate_override_reason"])
    _report_progress(total_rows)

    # Single summary AuditLog per batch (prevents AuditLog flooding on large imports)
    record_audit(
        actor=actor,
        action="import.committed",
        object_type="ImportBatch",
        object_id=batch.id,
        summary=f"Commit {batch.batch_code}: {created_count} entitas tersimpan",
        metadata={
            "batch_code": batch.batch_code,
            "dataset_type": batch.dataset_type,
            "total_rows": total_rows,
            "created_count": created_count,
            "created_participants": created_participants_count,
            "updated_participants": updated_participants_count,
            "created_screenings": created_screenings_count,
        },
    )
    return created_count
