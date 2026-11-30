"""Views for master schools & aliases (strictly restricted to Puskesmas staff)."""
from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect, render

from apps.accounts.models import User
from apps.accounts.permissions import require_roles
from apps.lifecycle.services import record_audit
from apps.schools.forms import SchoolAliasForm, SchoolForm
from apps.schools.selectors import visible_schools


@require_roles(User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
def school_list(request):
    schools = visible_schools(request.user)
    school_form = SchoolForm()
    alias_form = SchoolAliasForm()

    if request.method == "POST":
        action = request.POST.get("form_action")
        if action == "add_school":
            school_form = SchoolForm(request.POST)
            if school_form.is_valid():
                with transaction.atomic():
                    school = school_form.save()
                    record_audit(
                        actor=request.user,
                        action="school.created",
                        object_type="School",
                        object_id=school.id,
                        summary=f"Menambahkan sekolah {school.name}",
                    )
                messages.success(request, f"Sekolah {school.name} berhasil ditambahkan.")
                return redirect("schools:list")
        elif action == "add_alias":
            alias_form = SchoolAliasForm(request.POST)
            if alias_form.is_valid():
                with transaction.atomic():
                    alias = alias_form.save()
                    record_audit(
                        actor=request.user,
                        action="school_alias.created",
                        object_type="SchoolAlias",
                        object_id=alias.id,
                        summary=f"Menambahkan alias '{alias.alias_name}' untuk {alias.school.name}",
                    )
                messages.success(request, f"Alias '{alias.alias_name}' berhasil disimpan.")
                return redirect("schools:list")

    return render(
        request,
        "portal_puskesmas/schools.html",
        {
            "schools": schools,
            "school_form": school_form,
            "alias_form": alias_form,
            "active_nav": "schools",
        },
    )
