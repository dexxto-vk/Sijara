"""Views for participant management, search, and screening target sets (Puskesmas staff only)."""
from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import redirect, render
from apps.accounts.models import User
from apps.accounts.permissions import require_roles
from apps.participants.forms import ParticipantCreateForm, TargetSetForm
from apps.participants.models import GRADE_CHOICES, TargetSet
from apps.participants.services import create_participant_with_enrollment, find_duplicate_match, search_participants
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
            if match_type == "EXACT_NIK":
                messages.warning(
                    request,
                    f"NIK sudah terdaftar pada peserta {existing.sijara_id} ({existing.full_name}). Tidak dibuat duplikat.",
                )
                return redirect("participants:list")
            participant = create_participant_with_enrollment(
                actor=request.user,
                full_name=cd["full_name"],
                school=cd["school"],
                grade=cd["grade"],
                nik_plain=cd["nik_plain"],
                nisn=cd["nisn"],
                dob=cd["dob"],
                sex=cd["sex"],
                address_text=cd["address_text"],
            )
            if match_type == "CANDIDATE_REVIEW":
                messages.info(
                    request,
                    f"Peserta {participant.sijara_id} disimpan. Catatan: ditemukan nama/identitas mirip ({existing.sijara_id}); tidak digabung otomatis.",
                )
            else:
                messages.success(request, f"Peserta {participant.sijara_id} berhasil ditambahkan.")
            return redirect("participants:list")

    q = request.GET.get("q", "")
    school_id = request.GET.get("school", "")
    grade = request.GET.get("grade", "")
    qs = search_participants(query=q, school_id=school_id, grade=grade)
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
            "active_nav": "participants",
        },
    )


@require_roles(User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
def target_list(request):
    form = TargetSetForm()
    if request.method == "POST":
        form = TargetSetForm(request.POST)
        if form.is_valid():
            obj = form.save()
            messages.success(request, f"Target sasaran {obj.school.name} berhasil disimpan.")
            return redirect("participants:targets")

    targets = TargetSet.objects.select_related("school", "period").prefetch_related("members")
    return render(
        request,
        "participants/targets.html",
        {
            "targets": targets,
            "form": form,
            "active_nav": "targets",
        },
    )
