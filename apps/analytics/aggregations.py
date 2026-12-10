"""Database-level ORM aggregations for Screening Coverage, Instrument-Agnostic Screening, Risk Q7-Q11, Case Management, Data Quality, and Teacher Small-Group Suppression."""
import datetime
from collections import defaultdict

from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncMonth

from apps.analytics.models import DenominatorSource
from apps.cases.models import CaseStatusTransition, FollowUpCase, ReferralRecord
from apps.documentation.models import FollowUpRecord
from apps.imports.models import ImportRow
from apps.participants.models import Participant, ReportingPeriod, ScreeningRecord, TargetMember, TargetSet
from apps.schools.models import School
from apps.schools.selectors import authorized_school_ids
from apps.screening.models import AlgorithmVersion, RiskIndicator, ScreeningResult
from apps.screening.services import normalize_binary_answer

SUPPRESSED_LABEL = "<5 (disamarkan demi privasi)"
COMPLEMENTARY_SUPPRESSED_LABEL = "Disamarkan demi privasi"
NO_DENOMINATOR_MSG = "Data sasaran belum tersedia."
RECONCILIATION_MSG = "Perlu rekonsiliasi data sasaran."


def apply_teacher_cell_suppression(counts: dict[str, int]) -> dict[str, dict]:
    """
    Apply n < 5 suppression + complementary suppression to a mutually exclusive breakdown dict.
    - 0 -> visible as 0
    - 1..4 -> suppressed ("<5 (disamarkan demi privasi)", chart_value=None)
    - >=5 -> visible as exact integer, EXCEPT if exactly ONE category was suppressed (primary),
      then the smallest other non-zero category is ALSO suppressed (complementary) so hidden values
      cannot be reconstructed via subtraction, totals, or percentages.
    """
    primary_suppressed = {k for k, v in counts.items() if 0 < v < 5}
    complementary_suppressed: set[str] = set()

    if len(primary_suppressed) == 1:
        other_nonzero = [(v, k) for k, v in counts.items() if k not in primary_suppressed and v > 0]
        if other_nonzero:
            other_nonzero.sort(key=lambda pair: (pair[0], pair[1]))
            complementary_suppressed.add(other_nonzero[0][1])

    all_suppressed = primary_suppressed | complementary_suppressed
    total_all = sum(counts.values())
    has_any_suppression = len(all_suppressed) > 0

    result = {}
    for k, v in counts.items():
        if k in all_suppressed:
            is_comp = k in complementary_suppressed
            result[k] = {
                "display": COMPLEMENTARY_SUPPRESSED_LABEL if is_comp else SUPPRESSED_LABEL,
                "chart_value": None,
                "pct_display": "Disamarkan",
                "suppressed": True,
                "complementary": is_comp,
            }
        else:
            pct = round((v / total_all) * 100, 1) if (total_all > 0 and not has_any_suppression) else None
            result[k] = {
                "display": str(v),
                "chart_value": v,
                "pct_display": f"{pct}%" if pct is not None else ("0%" if v == 0 else "Disamarkan"),
                "suppressed": False,
                "complementary": False,
            }
    return result


def summarize_teacher_suppressed_total(
    counts: dict[str, int],
    suppressed_cells: dict[str, dict],
) -> dict:
    """
    Compute total row for teacher breakdown with reconstruction protection:
    - If 0 < total < 5 -> suppress total.
    - If exactly ONE primary cell was suppressed and NO complementary cell was suppressed
      (e.g. Normal=0, Ringan=0, Berat=3 -> Total=3), suppress total so hidden count cannot be reconstructed.
    """
    total_all = sum(counts.values())
    primary_suppressed = [k for k, v in suppressed_cells.items() if v.get("suppressed") and not v.get("complementary")]
    comp_suppressed = [k for k, v in suppressed_cells.items() if v.get("complementary")]
    reconstructable = (0 < total_all < 5) or (len(primary_suppressed) == 1 and len(comp_suppressed) == 0)
    if reconstructable:
        is_primary_total = 0 < total_all < 5
        return {
            "display": SUPPRESSED_LABEL if is_primary_total else COMPLEMENTARY_SUPPRESSED_LABEL,
            "chart_value": None,
            "suppressed": True,
            "complementary": not is_primary_total,
        }
    return {
        "display": str(total_all),
        "chart_value": total_all,
        "suppressed": False,
    }


def _filter_screenings_qs(
    *,
    user,
    school_id: str = "",
    kelurahan: str = "",
    period_id: str = "",
    instrument_code: str = "",
    grade: str = "",
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
    year: str = "",
):
    # P09-01: Never count refused (DECLINED) consent records as screened participants or encounters.
    qs = ScreeningRecord.objects.exclude(
        consent_status=ScreeningRecord.ConsentStatus.DECLINED
    ).select_related("school", "period", "participant")
    if user.is_guru_role:
        qs = qs.filter(school_id__in=authorized_school_ids(user))
    if school_id:
        qs = qs.filter(school_id=school_id)
    if kelurahan:
        qs = qs.filter(school__kelurahan__icontains=kelurahan.strip())
    if period_id:
        qs = qs.filter(period_id=period_id)
    if instrument_code:
        qs = qs.filter(instrument_code=instrument_code)
    if grade and str(grade).isdigit():
        qs = qs.filter(participant__enrollments__grade=int(grade), participant__enrollments__is_current=True)
    if date_from:
        qs = qs.filter(screening_date__gte=date_from)
    if date_to:
        qs = qs.filter(screening_date__lte=date_to)
    if year and str(year).isdigit():
        qs = qs.filter(screening_date__year=int(year))
    return qs.distinct()


def compute_screening_coverage(
    *,
    user,
    denominator_source: str = DenominatorSource.AUTO_INDIVIDUAL_FIRST,
    school_id: str = "",
    kelurahan: str = "",
    period_id: str = "",
    instrument_code: str = "",
    grade: str = "",
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
    year: str = "",
) -> dict:
    """
    Compute screening coverage across 3 strict denominator modes (NEVER summing individual + aggregate).
    Preserves >100% actual percentage with reconciliation warning and displays exact denominator source.
    """
    schools_qs = School.objects.filter(active=True)
    if user.is_guru_role:
        schools_qs = schools_qs.filter(id__in=authorized_school_ids(user))
    if school_id:
        schools_qs = schools_qs.filter(id=school_id)
    if kelurahan:
        schools_qs = schools_qs.filter(kelurahan__icontains=kelurahan.strip())

    scr_qs = _filter_screenings_qs(
        user=user,
        school_id=school_id,
        kelurahan=kelurahan,
        period_id=period_id,
        instrument_code=instrument_code,
        grade=grade,
        date_from=date_from,
        date_to=date_to,
        year=year,
    )

    ts_qs = TargetSet.objects.filter(school__in=schools_qs)
    if period_id:
        ts_qs = ts_qs.filter(period_id=period_id)
    if instrument_code:
        ts_qs = ts_qs.filter(instrument_code=instrument_code)
    if grade and str(grade).isdigit():
        ts_qs = ts_qs.filter(grade=int(grade))

    # DB-level aggregation of eligible individual TargetMembers per (school_id, period_id)
    indiv_counts_by_sp: dict[tuple, int] = defaultdict(int)
    indiv_rows = (
        TargetMember.objects.filter(
            target_set__in=ts_qs.filter(mode=TargetSet.Mode.INDIVIDUAL),
            eligibility_status=TargetMember.Eligibility.ELIGIBLE,
        )
        .values("target_set__school_id", "target_set__period_id")
        .annotate(cnt=Count("participant_id", distinct=True))
    )
    for row in indiv_rows:
        indiv_counts_by_sp[(row["target_set__school_id"], row["target_set__period_id"])] = row["cnt"]

    # DB-level aggregation of aggregate TargetSets per (school_id, period_id)
    agg_counts_by_sp: dict[tuple, int] = defaultdict(int)
    agg_rows = (
        ts_qs.filter(mode=TargetSet.Mode.AGGREGATE, target_count__gt=0).order_by()
        .values("school_id", "period_id")
        .annotate(cnt=Sum("target_count"))
    )
    for row in agg_rows:
        agg_counts_by_sp[(row["school_id"], row["period_id"])] = row["cnt"] or 0

    # Resolve target per school without ever adding individual + aggregate for the same (school, period)
    school_target_map: dict = defaultdict(int)
    school_source_labels: dict = defaultdict(set)
    all_sp_keys = set(indiv_counts_by_sp.keys()) | set(agg_counts_by_sp.keys())
    for sid, pid in all_sp_keys:
        ind_val = indiv_counts_by_sp.get((sid, pid), 0)
        agg_val = agg_counts_by_sp.get((sid, pid), 0)
        if denominator_source == DenominatorSource.INDIVIDUAL_ONLY:
            if ind_val > 0:
                school_target_map[sid] += ind_val
                school_source_labels[sid].add("Sasaran Individual (TargetMember)")
        elif denominator_source == DenominatorSource.AGGREGATE_ONLY:
            if agg_val > 0:
                school_target_map[sid] += agg_val
                school_source_labels[sid].add("Sasaran Agregat")
        else:  # AUTO_INDIVIDUAL_FIRST
            if ind_val > 0:
                school_target_map[sid] += ind_val
                school_source_labels[sid].add("Sasaran Individual (TargetMember)")
            elif agg_val > 0:
                school_target_map[sid] += agg_val
                school_source_labels[sid].add("Sasaran Agregat")

    # DB-level screening counts per school
    scr_by_school = {
        r["school_id"]: r
        for r in scr_qs.order_by().values("school_id").annotate(
            unique_screened=Count("participant_id", distinct=True),
            total_encounters=Count("id"),
        )
    }

    res_qs = ScreeningResult.objects.filter(is_latest=True, screening__in=scr_qs)
    completed_screenings = res_qs.filter(completion_status=ScreeningResult.CompletionStatus.COMPLETE).count()
    incomplete_screenings = res_qs.exclude(completion_status=ScreeningResult.CompletionStatus.COMPLETE).count()

    by_school = []
    by_kelurahan_acc: dict[str, dict] = defaultdict(lambda: {"target": 0, "unique_screened": 0, "encounters": 0})
    by_level_acc: dict[str, dict] = defaultdict(lambda: {"target": 0, "unique_screened": 0, "encounters": 0})

    total_targets = 0
    for s in schools_qs.order_by("name"):
        tgt = school_target_map.get(s.id, 0)
        sc = scr_by_school.get(s.id, {"unique_screened": 0, "total_encounters": 0})
        u_scr = sc["unique_screened"]
        enc = sc["total_encounters"]
        total_targets += tgt

        if tgt > 0:
            pct = round((u_scr / tgt) * 100, 1)
            reconcile = u_scr > tgt
            note = RECONCILIATION_MSG if reconcile else ""
            not_yet = max(tgt - u_scr, 0)
        else:
            pct = None
            reconcile = False
            note = NO_DENOMINATOR_MSG
            not_yet = None

        src_lbl = ", ".join(sorted(school_source_labels.get(s.id, set()))) or NO_DENOMINATOR_MSG
        by_school.append({
            "school_id": str(s.id),
            "school_name": s.name,
            "level": s.get_level_display(),
            "kelurahan": s.kelurahan or "-",
            "target_count": tgt,
            "unique_screened": u_scr,
            "total_encounters": enc,
            "not_yet_screened": not_yet,
            "coverage_pct": pct,
            "reconciliation_flag": reconcile,
            "status_note": note,
            "denominator_source_used": src_lbl,
        })

        kel_key = s.kelurahan or "Tidak Tercatat"
        by_kelurahan_acc[kel_key]["target"] += tgt
        by_kelurahan_acc[kel_key]["unique_screened"] += u_scr
        by_kelurahan_acc[kel_key]["encounters"] += enc

        lvl_key = s.get_level_display()
        by_level_acc[lvl_key]["target"] += tgt
        by_level_acc[lvl_key]["unique_screened"] += u_scr
        by_level_acc[lvl_key]["encounters"] += enc

    total_unique_screened = scr_qs.values("participant_id").distinct().count()
    total_encounters = scr_qs.count()

    if total_targets > 0:
        overall_pct = round((total_unique_screened / total_targets) * 100, 1)
        overall_reconcile = total_unique_screened > total_targets
        overall_note = RECONCILIATION_MSG if overall_reconcile else ""
        not_yet_total = max(total_targets - total_unique_screened, 0)
    else:
        overall_pct = None
        overall_reconcile = False
        overall_note = NO_DENOMINATOR_MSG
        not_yet_total = None

    by_kelurahan = []
    for k, v in sorted(by_kelurahan_acc.items()):
        pct = round((v["unique_screened"] / v["target"]) * 100, 1) if v["target"] > 0 else None
        by_kelurahan.append({
            "kelurahan": k,
            "target_count": v["target"],
            "unique_screened": v["unique_screened"],
            "total_encounters": v["encounters"],
            "coverage_pct": pct,
            "reconciliation_flag": v["target"] > 0 and v["unique_screened"] > v["target"],
        })

    by_level = []
    for k, v in sorted(by_level_acc.items()):
        pct = round((v["unique_screened"] / v["target"]) * 100, 1) if v["target"] > 0 else None
        by_level.append({
            "level": k,
            "target_count": v["target"],
            "unique_screened": v["unique_screened"],
            "total_encounters": v["encounters"],
            "coverage_pct": pct,
        })

    monthly_trends = [
        {
            "month": row["month"].strftime("%m/%Y") if row["month"] else "-",
            "unique_screened": row["unique_screened"],
            "encounters": row["encounters"],
        }
        for row in scr_qs.order_by().annotate(month=TruncMonth("screening_date"))
        .values("month")
        .annotate(unique_screened=Count("participant_id", distinct=True), encounters=Count("id"))
        .order_by("month")
    ]

    by_instrument = list(
        scr_qs.order_by().values("instrument_code")
        .annotate(unique_screened=Count("participant_id", distinct=True), encounters=Count("id"))
        .order_by("instrument_code")
    )

    used_sources = sorted({s for sset in school_source_labels.values() for s in sset})
    return {
        "denominator_source_selected": denominator_source,
        "denominator_source_used": ", ".join(used_sources) if used_sources else NO_DENOMINATOR_MSG,
        "total_targets": total_targets,
        "total_unique_screened": total_unique_screened,
        "total_encounters": total_encounters,
        "not_yet_screened": not_yet_total,
        "completed_screenings": completed_screenings,
        "incomplete_screenings": incomplete_screenings,
        "overall_coverage_pct": overall_pct,
        "reconciliation_flag": overall_reconcile,
        "status_note": overall_note,
        "by_school": by_school,
        "by_kelurahan": by_kelurahan,
        "by_level": by_level,
        "monthly_trends": monthly_trends,
        "by_instrument": by_instrument,
    }


def compute_screening_analytics(
    *,
    user,
    school_id: str = "",
    kelurahan: str = "",
    period_id: str = "",
    instrument_code: str = "",
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
    year: str = "",
) -> dict:
    """
    Instrument-agnostic screening analytics with algorithm version traceability and compatibility warning.
    Separates valid completed denominator from incomplete/invalid results.
    """
    scr_qs = _filter_screenings_qs(
        user=user,
        school_id=school_id,
        kelurahan=kelurahan,
        period_id=period_id,
        instrument_code=instrument_code,
        date_from=date_from,
        date_to=date_to,
        year=year,
    )
    res_qs = ScreeningResult.objects.filter(is_latest=True, screening__in=scr_qs).select_related(
        "algorithm_version", "algorithm_version__instrument"
    )

    algo_ids = list(res_qs.values_list("algorithm_version_id", flat=True).distinct())
    algos = list(AlgorithmVersion.objects.filter(id__in=algo_ids).select_related("instrument"))
    rule_signatures = {str(a.scoring_rules) for a in algos}
    comparability_warning = len(algos) > 1 and len(rule_signatures) > 1
    comparability_note = (
        "Terdapat lebih dari satu versi algoritma dengan aturan skoring berbeda pada filter ini; "
        "hasil dipisahkan per versi algoritma agar tidak menggabungkan interpretasi yang tidak kompatibel."
        if comparability_warning
        else ""
    )

    def _domain_counts(qs, field_name: str) -> dict:
        agg = qs.aggregate(
            normal=Count("id", filter=Q(**{field_name: ScreeningResult.Category.NORMAL})),
            ringan=Count("id", filter=Q(**{field_name: ScreeningResult.Category.RINGAN})),
            berat=Count("id", filter=Q(**{field_name: ScreeningResult.Category.BERAT})),
            incomplete=Count("id", filter=Q(**{field_name: ScreeningResult.Category.INCOMPLETE})),
            invalid=Count("id", filter=Q(**{field_name: ScreeningResult.Category.INVALID})),
        )
        valid_denom = agg["normal"] + agg["ringan"] + agg["berat"]
        return {
            "NORMAL": agg["normal"],
            "RINGAN": agg["ringan"],
            "BERAT": agg["berat"],
            "INCOMPLETE": agg["incomplete"],
            "INVALID": agg["invalid"],
            "valid_denominator": valid_denom,
        }

    anxiety = _domain_counts(res_qs, "anxiety_category")
    depression = _domain_counts(res_qs, "depression_category")

    by_version = []
    for a in algos:
        v_qs = res_qs.filter(algorithm_version=a)
        by_version.append({
            "instrument_code": a.instrument.code,
            "version_number": a.version_number,
            "status": a.get_status_display(),
            "total_results": v_qs.count(),
            "anxiety": _domain_counts(v_qs, "anxiety_category"),
            "depression": _domain_counts(v_qs, "depression_category"),
        })

    by_age_group = list(
        scr_qs.order_by().values("bnba_age_range")
        .annotate(unique_participants=Count("participant_id", distinct=True), encounters=Count("id"))
        .order_by("bnba_age_range")
    )

    return {
        "total_unique_screened": scr_qs.values("participant_id").distinct().count(),
        "total_completed_records": res_qs.filter(completion_status=ScreeningResult.CompletionStatus.COMPLETE).count(),
        "total_incomplete_records": res_qs.filter(completion_status=ScreeningResult.CompletionStatus.INCOMPLETE).count(),
        "total_invalid_records": res_qs.filter(completion_status=ScreeningResult.CompletionStatus.INVALID).count(),
        "anxiety": anxiety,
        "depression": depression,
        "algorithm_versions": [f"{a.instrument.code} {a.version_number}" for a in algos],
        "comparability_warning": comparability_warning,
        "comparability_note": comparability_note,
        "by_version": by_version,
        "by_age_group": by_age_group,
        "interpretation_disclaimer": "Hasil skrining adalah indikasi kemungkinan gejala, bukan diagnosis psikiatri atau prevalensi klinis.",
    }


def compute_risk_analytics(
    *,
    user,
    school_id: str = "",
    period_id: str = "",
    date_from: datetime.date | None = None,
    date_to: datetime.date | None = None,
) -> dict:
    """Q7-Q11 independent risk indicator analytics strictly for Puskesmas staff (participants vs encounters)."""
    if not user or not user.is_puskesmas_staff:
        raise PermissionDenied("Guru tidak diperbolehkan mengakses analitik indikator risiko Q7-Q11.")

    scr_qs = _filter_screenings_qs(
        user=user, school_id=school_id, period_id=period_id, date_from=date_from, date_to=date_to
    )
    items = {
        f"q{i}": {
            "code": f"Q{i}",
            "positive_encounters": 0,
            "negative_encounters": 0,
            "missing_encounters": 0,
            "invalid_encounters": 0,
            "positive_participants": set(),
        }
        for i in range(7, 12)
    }

    for pid, raw_resp in scr_qs.order_by().values_list("participant_id", "raw_responses").iterator(chunk_size=500):
        raw = raw_resp or {}
        for i in range(7, 12):
            key = f"q{i}"
            val = raw.get(key)
            if val is None:
                val = raw.get(key.upper())
            norm = normalize_binary_answer(val)
            if norm == "Ya":
                items[key]["positive_encounters"] += 1
                items[key]["positive_participants"].add(pid)
            elif norm == "Tidak":
                items[key]["negative_encounters"] += 1
            elif norm == "INVALID":
                items[key]["invalid_encounters"] += 1
            else:
                items[key]["missing_encounters"] += 1

    formatted_items = []
    all_positive_participants = set()
    for i in range(7, 12):
        it = items[f"q{i}"]
        all_positive_participants |= it["positive_participants"]
        formatted_items.append({
            "code": it["code"],
            "positive_participants": len(it["positive_participants"]),
            "positive_encounters": it["positive_encounters"],
            "negative_encounters": it["negative_encounters"],
            "missing_encounters": it["missing_encounters"],
            "invalid_encounters": it["invalid_encounters"],
        })

    ri_qs = RiskIndicator.objects.filter(result__is_latest=True, screening__in=scr_qs)
    review_required_encounters = ri_qs.values("screening_id").distinct().count()
    linked_to_case_encounters = FollowUpCase.objects.filter(source_screening__in=scr_qs, linked_risk_indicators__isnull=False).values("source_screening_id").distinct().count()

    return {
        "items": formatted_items,
        "total_unique_participants_with_any_risk": len(all_positive_participants),
        "review_required_encounters": review_required_encounters,
        "linked_to_case_encounters": linked_to_case_encounters,
    }


def compute_case_analytics(
    *,
    user,
    school_id: str = "",
    period_id: str = "",
    status: str = "",
    assigned_staff_id: str = "",
    priority: str = "",
    referral_status: str = "",
) -> dict:
    if not user or not user.is_puskesmas_staff:
        raise PermissionDenied("Hanya staf Puskesmas yang dapat mengakses analitik manajemen kasus.")

    qs = FollowUpCase.objects.filter(is_archived=False)
    if school_id:
        qs = qs.filter(school_id=school_id)
    if period_id:
        qs = qs.filter(reporting_period_id=period_id)
    if status:
        qs = qs.filter(status=status)
    if assigned_staff_id:
        qs = qs.filter(assigned_staff_id=assigned_staff_id)
    if priority:
        qs = qs.filter(priority=priority)
    if referral_status:
        qs = qs.filter(referrals__status=referral_status).distinct()

    case_agg = qs.aggregate(
        total=Count("id"),
        new=Count("id", filter=Q(status=FollowUpCase.Status.NEW)),
        pending_review=Count("id", filter=Q(status=FollowUpCase.Status.PENDING_REVIEW)),
        under_assessment=Count("id", filter=Q(status=FollowUpCase.Status.UNDER_ASSESSMENT)),
        follow_up_in_progress=Count("id", filter=Q(status=FollowUpCase.Status.FOLLOW_UP_IN_PROGRESS)),
        waiting_for_family=Count("id", filter=Q(status=FollowUpCase.Status.WAITING_FOR_FAMILY)),
        referred=Count("id", filter=Q(status=FollowUpCase.Status.REFERRED)),
        waiting_for_referral_result=Count("id", filter=Q(status=FollowUpCase.Status.WAITING_FOR_REFERRAL_RESULT)),
        completed=Count("id", filter=Q(status=FollowUpCase.Status.COMPLETED)),
        closed=Count("id", filter=Q(status=FollowUpCase.Status.CLOSED)),
        unassigned=Count("id", filter=Q(assigned_staff__isnull=True)),
    )
    reopened_cases = CaseStatusTransition.objects.filter(case__in=qs, is_reopen=True).values("case_id").distinct().count()

    fu_qs = FollowUpRecord.objects.filter(case__in=qs)
    fu_agg = fu_qs.aggregate(
        total=Count("id"),
        parent_contacts=Count("id", filter=Q(activity_type=FollowUpRecord.ActivityType.PARENT_CONTACT)),
        school_coordination=Count("id", filter=Q(activity_type=FollowUpRecord.ActivityType.SCHOOL_COORDINATION)),
        assessments=Count("id", filter=Q(activity_type=FollowUpRecord.ActivityType.ASSESSMENT)),
        home_visits=Count("id", filter=Q(activity_type=FollowUpRecord.ActivityType.HOME_VISIT)),
        referrals=Count("id", filter=Q(activity_type=FollowUpRecord.ActivityType.REFERRAL)),
    )

    ref_qs = ReferralRecord.objects.filter(case__in=qs)
    ref_agg = ref_qs.aggregate(
        total=Count("id"),
        initiated=Count("id", filter=Q(status__in=[ReferralRecord.Status.PREPARING, ReferralRecord.Status.REFERRED])),
        accepted=Count("id", filter=Q(status=ReferralRecord.Status.ACCEPTED)),
        waiting_service=Count("id", filter=Q(status=ReferralRecord.Status.WAITING_FOR_SERVICE)),
        completed=Count("id", filter=Q(status=ReferralRecord.Status.COMPLETED)),
        undocumented_outcomes=Count("id", filter=Q(follow_up_result="")),
    )

    by_staff = list(
        qs.order_by().values("assigned_staff__full_name")
        .annotate(total=Count("id"))
        .order_by("-total")
    )

    return {
        "cases": {**case_agg, "reopened": reopened_cases},
        "follow_ups": fu_agg,
        "referrals": ref_agg,
        "by_staff": by_staff,
    }


def compute_data_quality_metrics(*, user) -> dict:
    """Data quality overview respecting optional NIK policy (missing NIK is informational, never an error)."""
    if not user or not user.is_puskesmas_staff:
        raise PermissionDenied("Hanya staf Puskesmas yang dapat mengakses analitik kualitas data.")

    total_participants = Participant.objects.count()
    missing_nik = Participant.objects.filter(nik_hash__isnull=True).count() + Participant.objects.filter(nik_hash="").count()
    incomplete_profiles = Participant.objects.filter(Q(dob__isnull=True, age_years__isnull=True) | Q(sex__isnull=True)).count()
    missing_school_enrollment = Participant.objects.exclude(enrollments__is_current=True).count()
    schools_without_target = School.objects.filter(active=True).exclude(target_sets__isnull=False).count()
    duplicate_candidates_pending = ImportRow.objects.filter(state=ImportRow.State.NEEDS_REVIEW).count()
    unresolved_import_errors = ImportRow.objects.filter(state=ImportRow.State.ERROR).count()
    invalid_screening_responses = ScreeningResult.objects.filter(
        is_latest=True, completion_status=ScreeningResult.CompletionStatus.INVALID
    ).count()

    return {
        "total_participants": total_participants,
        "incomplete_profiles": incomplete_profiles,
        "missing_nik_optional": missing_nik,
        "missing_nik_note": "NIK bersifat opsional; ketidaktersediaan NIK bukan kesalahan data.",
        "missing_school_enrollment": missing_school_enrollment,
        "schools_without_target": schools_without_target,
        "duplicate_candidates_pending": duplicate_candidates_pending,
        "unresolved_import_errors": unresolved_import_errors,
        "invalid_screening_responses": invalid_screening_responses,
    }


def compare_reporting_periods(*, user, period_a: ReportingPeriod, period_b: ReportingPeriod, denominator_source: str = DenominatorSource.AUTO_INDIVIDUAL_FIRST) -> dict:
    cov_a = compute_screening_coverage(user=user, period_id=str(period_a.id), denominator_source=denominator_source)
    cov_b = compute_screening_coverage(user=user, period_id=str(period_b.id), denominator_source=denominator_source)
    return {
        "period_a": {"label": period_a.label, "coverage": cov_a},
        "period_b": {"label": period_b.label, "coverage": cov_b},
        "delta_unique_screened": cov_b["total_unique_screened"] - cov_a["total_unique_screened"],
        "delta_encounters": cov_b["total_encounters"] - cov_a["total_encounters"],
    }
