"""Views for participant list/search, participant detail/edit/transfer/screening, targets, and periods."""
from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render

from apps.accounts.models import User
from apps.accounts.permissions import require_roles
from apps.participants.forms import (
    IndividualTargetForm,
    ParticipantCreateForm,
    ParticipantEditForm,
    ReportingPeriodForm,
    SchoolTransferForm,
    ScreeningRecordForm,
    TargetSetForm,
)
from apps.participants.models import GRADE_CHOICES, Participant, ReportingPeriod, TargetMember, TargetSet
from apps.participants.normalizers import parse_flexible_date
from apps.participants.services import (
    create_participant_with_enrollment,
    find_duplicate_match,
    record_screening_encounter,
    search_participants,
    search_screenings,
    transfer_participant_school,
    update_participant_profile,
)
from apps.schools.models import School


@require_roles(User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
def participant_list(request):
    form = ParticipantCreateForm()
    if request.method == "POST":
        form = ParticipantCreateForm(request.POST)
        if form.is_valid():
            cd = form.cleaned_data
            match_type, existing = find_duplicate_match(
                full_name=cd["full_name"],
                nik_plain=cd["nik_plain"],
                nisn=cd["nisn"],
                dob=cd["dob"],
                school=cd["school"],
            )
            if match_type == "EXACT_MATCH":
                messages.warning(
                    request,
                    f"NIK sudah terdaftar pada peserta {existing.sijara_id} ({existing.full_name}). Tidak dibuat duplikat.",
                )
                return redirect("participants:detail", participant_id=existing.id)
            participant = create_participant_with_enrollment(
                actor=request.user,
                full_name=cd["full_name"],
                school=cd["school"],
                grade=cd["grade"],
                nik_plain=cd["nik_plain"],
                nisn=cd["nisn"],
                dob=cd["dob"],
                age_years=cd["age_years"],
                sex=cd["sex"],
                address_text=cd["address_text"],
                kelurahan=cd["kelurahan"],
                kecamatan=cd["kecamatan"],
                phone=cd["phone"],
            )
            if match_type in {"HIGH_CONFIDENCE_POSSIBLE", "UNCERTAIN"}:
                messages.info(
                    request,
                    f"Peserta {participant.sijara_id} disimpan. Ditemukan kandidat mirip ({existing.sijara_id}); tidak digabung otomatis.",
                )
            else:
                messages.success(request, f"Peserta {participant.sijara_id} berhasil ditambahkan.")
            return redirect("participants:list")

    q = request.GET.get("q", "")
    school_id = request.GET.get("school", "")
    grade = request.GET.get("grade", "")
    kelurahan = request.GET.get("kelurahan", "")
    kecamatan = request.GET.get("kecamatan", "")
    age = request.GET.get("age", "")
    qs = search_participants(
        user=request.user,
        query=q,
        school_id=school_id,
        grade=grade,
        kelurahan=kelurahan,
        kecamatan=kecamatan,
        age=age,
    )
    page_obj = Paginator(qs, 25).get_page(request.GET.get("page"))

    return render(
        request,
        "participants/list.html",
        {
            "page_obj": page_obj,
            "form": form,
            "schools": School.objects.filter(active=True),
            "grade_choices": GRADE_CHOICES,
            "q": q,
            "selected_school": school_id,
            "selected_grade": grade,
            "kelurahan": kelurahan,
            "kecamatan": kecamatan,
            "age": age,
            "active_nav": "participants",
        },
    )


@require_roles(User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
def participant_detail(request, participant_id):
    participant = get_object_or_404(Participant, id=participant_id)
    edit_form = ParticipantEditForm(
        initial={
            "full_name": participant.full_name,
            "nisn": participant.nisn or "",
            "dob": participant.dob,
            "age_years": participant.age_years,
            "sex": participant.sex or "",
            "address_text": participant.address_text,
            "kelurahan": participant.kelurahan,
            "kecamatan": participant.kecamatan,
            "phone": participant.phone,
        }
    )
    transfer_form = SchoolTransferForm()
    screening_form = ScreeningRecordForm()

    if request.method == "POST":
        action = request.POST.get("form_action")
        if action == "edit_profile":
            edit_form = ParticipantEditForm(request.POST)
            if edit_form.is_valid():
                cd = edit_form.cleaned_data
                update_participant_profile(
                    actor=request.user,
                    participant=participant,
                    full_name=cd["full_name"],
                    nik_plain=cd["nik_plain"],
                    nisn=cd["nisn"],
                    dob=cd["dob"],
                    age_years=cd["age_years"],
                    sex=cd["sex"],
                    address_text=cd["address_text"],
                    kelurahan=cd["kelurahan"],
                    kecamatan=cd["kecamatan"],
                    phone=cd["phone"],
                )
                messages.success(request, f"Profil {participant.sijara_id} diperbarui.")
                return redirect("participants:detail", participant_id=participant.id)
        elif action == "transfer_school":
            transfer_form = SchoolTransferForm(request.POST)
            if transfer_form.is_valid():
                cd = transfer_form.cleaned_data
                transfer_participant_school(
                    actor=request.user,
                    participant=participant,
                    new_school=cd["new_school"],
                    grade=cd["grade"],
                    school_year=cd["school_year"],
                    effective_date=cd["effective_date"],
                )
                messages.success(request, f"Riwayat pindah sekolah {participant.sijara_id} disimpan.")
                return redirect("participants:detail", participant_id=participant.id)
        elif action == "record_screening":
            screening_form = ScreeningRecordForm(request.POST)
            if screening_form.is_valid():
                cd = screening_form.cleaned_data
                enr = participant.current_enrollment
                if not enr:
                    messages.error(request, "Peserta belum memiliki penugasan sekolah aktif.")
                else:
                    rec = record_screening_encounter(
                        actor=request.user,
                        participant=participant,
                        school=enr.school,
                        period=cd["period"],
                        screening_date=cd["screening_date"],
                        instrument_code=cd["instrument_code"],
                        raw_responses={"notes": cd["notes"]},
                        consent_status=cd["consent_status"],
                        consent_source=cd.get("consent_source") or "Formulir Input Manual",
                    )
                    messages.success(request, f"Catatan skrining {rec.screening_code} disimpan (skoring aktif di S3).")
                return redirect("participants:detail", participant_id=participant.id)

    return render(
        request,
        "participants/detail.html",
        {
            "participant": participant,
            "enrollments": participant.enrollments.select_related("school").all(),
            "screenings": participant.screening_records.select_related("school", "period").all(),
            "change_logs": participant.change_logs.select_related("changed_by")[:20],
            "edit_form": edit_form,
            "transfer_form": transfer_form,
            "screening_form": screening_form,
            "active_nav": "participants",
        },
    )


@require_roles(User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
def target_list(request):
    target_form = TargetSetForm()
    ind_form = IndividualTargetForm()
    period_form = ReportingPeriodForm()

    if request.method == "POST":
        action = request.POST.get("form_action", "add_target")
        if action == "add_period":
            period_form = ReportingPeriodForm(request.POST)
            if period_form.is_valid():
                per = period_form.save()
                messages.success(request, f"Periode {per.label} ditambahkan.")
                return redirect("participants:targets")
        elif action == "add_individual":
            ind_form = IndividualTargetForm(request.POST)
            if ind_form.is_valid():
                cd = ind_form.cleaned_data
                TargetMember.objects.get_or_create(
                    target_set=cd["target_set"],
                    participant=cd["participant"],
                    defaults={"grade": cd["grade"], "academic_year": cd["academic_year"]},
                )
                messages.success(request, "Sasaran individu ditambahkan.")
                return redirect("participants:targets")
        else:
            target_form = TargetSetForm(request.POST)
            if target_form.is_valid():
                obj = target_form.save(commit=False)
                obj.created_by = request.user
                obj.save()
                messages.success(request, f"Target sasaran {obj.school.name} berhasil disimpan.")
                return redirect("participants:targets")

    targets = TargetSet.objects.select_related("school", "period").prefetch_related("members")
    periods = ReportingPeriod.objects.all()
    return render(
        request,
        "participants/targets.html",
        {
            "targets": targets,
            "periods": periods,
            "form": target_form,
            "ind_form": ind_form,
            "period_form": period_form,
            "active_nav": "targets",
        },
    )


@require_roles(User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
def screening_search_list(request):
    q = request.GET.get("q", "")
    school_id = request.GET.get("school", "")
    grade = request.GET.get("grade", "")
    period_id = request.GET.get("period", "")
    instrument = request.GET.get("instrument", "")
    source = request.GET.get("source", "")
    date_from_raw = request.GET.get("date_from", "")
    date_to_raw = request.GET.get("date_to", "")
    d_from, _ = parse_flexible_date(date_from_raw)
    d_to, _ = parse_flexible_date(date_to_raw)

    qs = search_screenings(
        user=request.user,
        query=q,
        school_id=school_id,
        grade=grade,
        period_id=period_id,
        instrument_code=instrument,
        source=source,
        date_from=d_from,
        date_to=d_to,
    )
    page_obj = Paginator(qs, 25).get_page(request.GET.get("page"))

    return render(
        request,
        "participants/screenings.html",
        {
            "page_obj": page_obj,
            "schools": School.objects.filter(active=True),
            "periods": ReportingPeriod.objects.all(),
            "grade_choices": GRADE_CHOICES,
            "q": q,
            "selected_school": school_id,
            "selected_grade": grade,
            "selected_period": period_id,
            "selected_instrument": instrument,
            "selected_source": source,
            "date_from": date_from_raw,
            "date_to": date_to_raw,
            "active_nav": "screenings",
        },
    )
