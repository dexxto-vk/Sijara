"""Views for Algorithm Version Management (Admin + PJ Keswa sign-off) and Clinical Scoring Results (Healthcare staff)."""
import json

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.permissions import require_roles
from apps.participants.models import Participant, ReportingPeriod, ScreeningRecord
from apps.participants.normalizers import parse_flexible_date
from apps.participants.services import record_screening_encounter
from apps.schools.models import School
from apps.screening.mmys_reference import (
    MMYS_10_18_QUESTIONS,
    MMYS_10_18_SCORING_RULES,
    MMYS_NON_DIAGNOSTIC_DISCLAIMER,
    MMYS_V1_CORE_QUESTIONS,
    SIJARA_SUPPLEMENTAL_SAFETY_QUESTIONS,
)
from apps.screening.models import AlgorithmVersion, Instrument
from apps.screening.selectors import visible_screening_results
from apps.screening.services import (
    activate_production_version,
    activate_simulation_version,
    create_algorithm_draft,
    ensure_default_mmys_instrument,
    get_active_algorithm,
    get_clinical_environment,
    recalculate_all_for_algorithm,
    record_clinical_sign_off,
    submit_for_clinical_sign_off,
    update_screening_consent,
    validate_algorithm_version,
)


@require_roles(User.Role.ADMIN, User.Role.PJ_KESWA)
def algorithm_management(request):
    ensure_default_mmys_instrument(actor=request.user if request.user.is_admin_role else None)

    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "clinical_sign_off":
                algo = get_object_or_404(AlgorithmVersion, id=request.POST.get("algo_id"))
                notes = request.POST.get("sign_off_notes", "")
                record_clinical_sign_off(pj_user=request.user, algo=algo, notes=notes)
                messages.success(request, f"Sign-off klinis PJ Keswa untuk {algo.version_number} tercatat.")
            else:
                if not request.user.is_admin_role:
                    raise PermissionDenied("Hanya Administrator yang berwenang mengelola versi algoritma.")
                if action == "create_draft":
                    inst = get_object_or_404(Instrument, id=request.POST.get("instrument_id"))
                    ver = request.POST.get("version_number", "").strip()
                    ref = request.POST.get("reference_document", "").strip()
                    desc = request.POST.get("change_description", "").strip()
                    rules_json = request.POST.get("scoring_rules_json", "").strip()
                    rules = json.loads(rules_json) if rules_json else MMYS_10_18_SCORING_RULES
                    algo = create_algorithm_draft(
                        admin_user=request.user,
                        instrument=inst,
                        version_number=ver,
                        scoring_rules=rules,
                        reference_document=ref,
                        change_description=desc,
                    )
                    messages.success(request, f"Draft algoritma {algo.version_number} dibuat.")
                elif action == "validate":
                    algo = get_object_or_404(AlgorithmVersion, id=request.POST.get("algo_id"))
                    rep = validate_algorithm_version(admin_user=request.user, algo=algo)
                    if rep["all_passed"]:
                        messages.success(request, f"Validasi lulus ({rep['passed_count']}/{rep['total']} test vector).")
                    else:
                        messages.error(request, f"Validasi gagal ({rep['failed_count']} kasus gagal). Tidak dapat diaktifkan.")
                elif action == "activate_simulation":
                    algo = get_object_or_404(AlgorithmVersion, id=request.POST.get("algo_id"))
                    activate_simulation_version(admin_user=request.user, algo=algo)
                    messages.success(request, f"{algo.version_number} diaktifkan untuk SIMULASI (data sintetis).")
                elif action == "submit_sign_off":
                    algo = get_object_or_404(AlgorithmVersion, id=request.POST.get("algo_id"))
                    reviewed = request.POST.get("handbook_reviewed") == "yes"
                    submit_for_clinical_sign_off(admin_user=request.user, algo=algo, handbook_reviewed=reviewed)
                    messages.info(request, f"{algo.version_number} diajukan untuk sign-off klinis PJ Keswa.")
                elif action == "activate_production":
                    algo = get_object_or_404(AlgorithmVersion, id=request.POST.get("algo_id"))
                    activate_production_version(admin_user=request.user, algo=algo)
                    messages.success(request, f"{algo.version_number} diaktifkan untuk PRODUKSI.")
                elif action == "recalculate":
                    algo = get_object_or_404(AlgorithmVersion, id=request.POST.get("algo_id"))
                    cnt = recalculate_all_for_algorithm(admin_user=request.user, algo=algo)
                    messages.info(request, f"Rekalkulasi terkontrol selesai ({cnt} catatan skrining).")
        except (ValidationError, json.JSONDecodeError) as exc:
            msg = "; ".join(exc.messages) if hasattr(exc, "messages") else f"Format JSON aturan tidak valid: {exc}"
            messages.error(request, msg)
        return redirect("screening:algorithms")

    instruments = Instrument.objects.all()
    versions = AlgorithmVersion.objects.select_related("instrument", "created_by", "clinical_sign_off_by", "approved_by")
    active_mmys = get_active_algorithm("MMYS_10_18")
    env_name = get_clinical_environment()
    return render(
        request,
        "screening/algorithms.html",
        {
            "instruments": instruments,
            "versions": versions,
            "active_mmys": active_mmys,
            "is_production_env": env_name == "PRODUCTION",
            "production_algo_missing": env_name == "PRODUCTION" and active_mmys is None,
            "active_nav": "algorithms",
        },
    )


@require_roles(User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
def scoring_results_list(request):
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "update_consent":
            scr = get_object_or_404(ScreeningRecord, id=request.POST.get("screening_id"))
            try:
                update_screening_consent(
                    actor=request.user,
                    screening=scr,
                    new_status=request.POST.get("consent_status", ""),
                    consent_source=request.POST.get("consent_source", ""),
                    reason=request.POST.get("reason", ""),
                )
                messages.success(request, f"Status persetujuan {scr.screening_code} berhasil diperbarui.")
            except (ValidationError, PermissionDenied) as exc:
                msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
                messages.error(request, msg)
            return redirect("screening:results")

        if action == "manual_mmys":
            participant = get_object_or_404(Participant, id=request.POST.get("participant_id"))
            period = get_object_or_404(ReportingPeriod, id=request.POST.get("period_id"))
            enr = participant.current_enrollment
            if not enr:
                messages.error(request, "Peserta belum memiliki penugasan sekolah aktif.")
                return redirect("screening:results")
            scr_date, err = parse_flexible_date(request.POST.get("screening_date"))
            if err or not scr_date:
                scr_date = timezone.localdate()
            raw_responses = {f"q{i}": request.POST.get(f"q{i}", "") for i in range(1, 12)}
            consent_status = request.POST.get("consent_status", ScreeningRecord.ConsentStatus.UNKNOWN)
            try:
                rec = record_screening_encounter(
                    actor=request.user,
                    participant=participant,
                    school=enr.school,
                    period=period,
                    screening_date=scr_date,
                    instrument_code="MMYS_10_18",
                    raw_responses=raw_responses,
                    consent_status=consent_status,
                    consent_source=request.POST.get("consent_source", "Formulir Skrining MMYS Manual"),
                    respondent_type=request.POST.get("respondent_type") or ScreeningRecord.RespondentType.UNSPECIFIED,
                    respondent_relationship=request.POST.get("respondent_relationship", ""),
                    screening_purpose=request.POST.get("screening_purpose", ScreeningRecord.ScreeningPurpose.ANNUAL_ROUTINE),
                    rescreening_reason=request.POST.get("rescreening_reason", ""),
                    supplemental_indicators_approved=(request.POST.get("supplemental_indicators_approved") == "yes"),
                    source=ScreeningRecord.Source.MANUAL,
                )
                if rec.consent_status == ScreeningRecord.ConsentStatus.DECLINED:
                    messages.info(request, f"Penolakan persetujuan untuk {rec.screening_code} dicatat tanpa menyimpan jawaban klinis.")
                elif rec.results.exists():
                    messages.success(request, f"Skrining {rec.screening_code} disimpan dan diproses oleh mesin skoring.")
                else:
                    messages.warning(
                        request,
                        f"Skrining {rec.screening_code} disimpan dengan status ditahan (periksa persetujuan OBTAINED, batas usia 7-18 tahun & kesesuaian responden, atau ketersediaan algoritma aktif).",
                    )
            except (ValidationError, PermissionDenied) as exc:
                msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
                messages.error(request, msg)
            return redirect("screening:results")

    school_id = request.GET.get("school", "")
    period_id = request.GET.get("period", "")
    completion = request.GET.get("completion", "")
    qs = visible_screening_results(request.user, school_id=school_id, period_id=period_id, completion=completion)
    page_obj = Paginator(qs, 25).get_page(request.GET.get("page"))

    participant_q = (request.GET.get("participant_q") or "").strip()
    if participant_q:
        from apps.participants.services import search_participants

        participants_qs = search_participants(user=request.user, query=participant_q)[:50]
    else:
        participants_qs = Participant.objects.prefetch_related("enrollments__school").order_by("-created_at")[:50]

    return render(
        request,
        "screening/results.html",
        {
            "page_obj": page_obj,
            "schools": School.objects.filter(active=True),
            "periods": ReportingPeriod.objects.all(),
            "participants": participants_qs,
            "participant_q": participant_q,
            "questions": MMYS_10_18_QUESTIONS,
            "core_questions": MMYS_V1_CORE_QUESTIONS,
            "supplemental_questions": SIJARA_SUPPLEMENTAL_SAFETY_QUESTIONS,
            "non_diagnostic_disclaimer": MMYS_NON_DIAGNOSTIC_DISCLAIMER,
            "consent_choices": ScreeningRecord.ConsentStatus.choices,
            "respondent_choices": ScreeningRecord.RespondentType.choices,
            "purpose_choices": ScreeningRecord.ScreeningPurpose.choices,
            "selected_school": school_id,
            "selected_period": period_id,
            "selected_completion": completion,
            "active_algo": get_active_algorithm("MMYS_10_18"),
            "active_nav": "scoring_results",
        },
    )
