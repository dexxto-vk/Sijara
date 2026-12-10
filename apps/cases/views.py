"""Views for Case Management Dashboard, Registry, Detail, Timeline, Assignment, Referrals, Search, and Export."""
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.permissions import require_roles
from apps.cases.exports import SENSITIVE_COLUMNS, STANDARD_COLUMNS, export_cases_dataset
from apps.cases.models import FollowUpCase, ReferralRecord
from apps.cases.selectors import get_case_dashboard_stats, get_case_timeline, search_cases
from apps.cases.services import (
    ALLOWED_TRANSITIONS,
    assign_case_priority,
    assign_case_staff,
    create_case_from_screening,
    create_manual_case,
    create_referral,
    reopen_closed_case,
    transition_case_status,
    update_referral_status,
)
from apps.documentation.models import FollowUpRecord, Visibility
from apps.documentation.services import create_follow_up_record
from apps.participants.models import Participant, ReportingPeriod, ScreeningRecord
from apps.participants.normalizers import parse_flexible_date
from apps.schools.models import School

STAFF_ROLES = (User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)


def _approved_staff_qs():
    return User.objects.filter(
        role__in=STAFF_ROLES,
        approval_status=User.ApprovalStatus.APPROVED,
        is_active=True,
    ).order_by("full_name")


@require_roles(*STAFF_ROLES)
def case_dashboard(request):
    school_id = request.GET.get("school", "")
    period_id = request.GET.get("period", "")
    status = request.GET.get("status", "")
    staff_id = request.GET.get("staff", "")
    stats = get_case_dashboard_stats(
        user=request.user,
        school_id=school_id,
        period_id=period_id,
        status=status,
        assigned_staff_id=staff_id,
    )
    urgent_cases = search_cases(user=request.user, school_id=school_id, period_id=period_id).filter(
        safety_assessment_flag=True
    ).exclude(status__in=[FollowUpCase.Status.COMPLETED, FollowUpCase.Status.CLOSED, FollowUpCase.Status.CANCELLED])[:10]

    return render(
        request,
        "cases/dashboard.html",
        {
            "stats": stats,
            "urgent_cases": urgent_cases,
            "schools": School.objects.filter(active=True),
            "periods": ReportingPeriod.objects.all(),
            "staff_list": _approved_staff_qs(),
            "status_choices": FollowUpCase.Status.choices,
            "selected_school": school_id,
            "selected_period": period_id,
            "selected_status": status,
            "selected_staff": staff_id,
            "active_nav": "cases_dashboard",
        },
    )


@require_roles(*STAFF_ROLES)
def case_list(request):
    if request.method == "POST" and request.POST.get("action") == "create_manual":
        try:
            participant = get_object_or_404(Participant, id=request.POST.get("participant_id"))
            period = get_object_or_404(ReportingPeriod, id=request.POST.get("period_id"))
            school_id = request.POST.get("school_id")
            if school_id:
                school = get_object_or_404(School, id=school_id)
            elif participant.current_enrollment:
                school = participant.current_enrollment.school
            else:
                raise ValidationError("Sekolah peserta wajib dipilih.")
            staff_id = request.POST.get("assigned_staff_id")
            staff = get_object_or_404(User, id=staff_id) if staff_id else None
            next_date, _ = parse_flexible_date(request.POST.get("next_follow_up_date"))
            case = create_manual_case(
                actor=request.user,
                participant=participant,
                school=school,
                period=period,
                case_category=request.POST.get("case_category") or FollowUpCase.Category.MANUAL_REFERRAL,
                initial_notes=request.POST.get("initial_notes", ""),
                assigned_staff=staff,
                next_follow_up_date=next_date,
            )
            messages.success(request, f"Kasus {case.case_code} berhasil dibuat.")
            return redirect("cases:detail", case_id=case.id)
        except (ValidationError, PermissionDenied) as exc:
            msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            messages.error(request, msg)
            return redirect("cases:list")

    qs = search_cases(
        user=request.user,
        query=request.GET.get("q", ""),
        school_id=request.GET.get("school", ""),
        period_id=request.GET.get("period", ""),
        status=request.GET.get("status", ""),
        priority=request.GET.get("priority", ""),
        assigned_staff_id=request.GET.get("staff", ""),
    )
    page_obj = Paginator(qs, 25).get_page(request.GET.get("page"))
    participant_q = (request.GET.get("participant_q") or "").strip()
    if participant_q:
        from apps.participants.services import search_participants

        participants_qs = search_participants(user=request.user, query=participant_q)[:50]
    else:
        participants_qs = Participant.objects.prefetch_related("enrollments__school").order_by("-created_at")[:50]

    return render(
        request,
        "cases/list.html",
        {
            "page_obj": page_obj,
            "schools": School.objects.filter(active=True),
            "periods": ReportingPeriod.objects.all(),
            "participants": participants_qs,
            "participant_q": participant_q,
            "staff_list": _approved_staff_qs(),
            "status_choices": FollowUpCase.Status.choices,
            "priority_choices": FollowUpCase.Priority.choices,
            "category_choices": FollowUpCase.Category.choices,
            "q": request.GET.get("q", ""),
            "selected_school": request.GET.get("school", ""),
            "selected_period": request.GET.get("period", ""),
            "selected_status": request.GET.get("status", ""),
            "selected_priority": request.GET.get("priority", ""),
            "selected_staff": request.GET.get("staff", ""),
            "active_nav": "cases_list",
        },
    )


@require_roles(*STAFF_ROLES)
def create_case_from_screening_view(request, screening_id):
    if request.method != "POST":
        return redirect("screening:results")
    screening = get_object_or_404(ScreeningRecord, id=screening_id)
    try:
        allow_extra = request.POST.get("allow_additional_episode") == "yes"
        reason = request.POST.get("additional_episode_reason", "")
        notes = request.POST.get("notes", "")
        case = create_case_from_screening(
            actor=request.user,
            screening=screening,
            allow_additional_episode=allow_extra,
            additional_episode_reason=reason,
            notes=notes,
        )
        messages.success(
            request,
            f"Kasus tindak lanjut {case.case_code} dibuka (Status: Menunggu Peninjauan — Menunggu Penilaian Prioritas Staf).",
        )
        return redirect("cases:detail", case_id=case.id)
    except (ValidationError, PermissionDenied) as exc:
        msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
        messages.error(request, msg)
        return redirect("screening:results")


@require_roles(*STAFF_ROLES)
def case_detail(request, case_id):
    case = get_object_or_404(
        FollowUpCase.objects.select_related(
            "participant", "school", "reporting_period", "assigned_staff", "source_screening", "source_result"
        ).prefetch_related("linked_risk_indicators", "follow_ups", "documents", "referrals"),
        id=case_id,
    )

    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "assign_priority":
                assign_case_priority(
                    actor=request.user,
                    case=case,
                    priority=request.POST.get("priority", ""),
                    reason=request.POST.get("priority_reason", ""),
                )
                messages.success(request, f"Prioritas operasional {case.case_code} diperbarui.")
            elif action == "assign_staff":
                staff_id = request.POST.get("staff_id")
                staff = get_object_or_404(User, id=staff_id) if staff_id else None
                assign_case_staff(
                    actor=request.user,
                    case=case,
                    new_staff=staff,
                    notes=request.POST.get("assignment_notes", ""),
                )
                messages.success(request, f"Penugasan staf untuk {case.case_code} diperbarui.")
            elif action == "transition_status":
                transition_case_status(
                    actor=request.user,
                    case=case,
                    new_status=request.POST.get("new_status", ""),
                    reason=request.POST.get("status_reason", ""),
                )
                messages.success(request, f"Status kasus {case.case_code} berhasil diubah.")
            elif action == "add_follow_up":
                act_date, _ = parse_flexible_date(request.POST.get("activity_date"))
                next_date, _ = parse_flexible_date(request.POST.get("next_follow_up_date"))
                close_after = request.POST.get("close_after_save") == "yes"
                close_status = request.POST.get("close_status") or FollowUpCase.Status.COMPLETED
                with transaction.atomic():
                    fu = create_follow_up_record(
                        actor=request.user,
                        case=case,
                        activity_date=act_date,
                        activity_type=request.POST.get("activity_type") or FollowUpRecord.ActivityType.INITIAL_REVIEW,
                        description=request.POST.get("description", ""),
                        outcome=request.POST.get("outcome", ""),
                        next_action=request.POST.get("next_action", ""),
                        next_follow_up_date=next_date,
                        visibility=request.POST.get("visibility") or Visibility.HEALTHCARE_ONLY,
                        school_summary=request.POST.get("school_summary", ""),
                    )
                    if close_after:
                        close_reason = (
                            (request.POST.get("status_reason") or "").strip()
                            or (request.POST.get("outcome") or "").strip()
                            or (request.POST.get("description") or "").strip()
                        )
                        transition_case_status(
                            actor=request.user,
                            case=case,
                            new_status=close_status,
                            reason=close_reason,
                            related_follow_up_code=fu.follow_up_code,
                        )
                if close_after:
                    messages.success(
                        request,
                        f"Catatan tindak lanjut {fu.follow_up_code} disimpan dan kasus {case.case_code} ditandai {case.get_status_display()}.",
                    )
                else:
                    messages.success(request, f"Dokumentasi tindak lanjut {fu.follow_up_code} berhasil dicatat.")
            elif action == "reopen_case":
                reopen_closed_case(
                    actor=request.user,
                    case=case,
                    reason=request.POST.get("reopen_reason", ""),
                )
                messages.warning(request, f"Kasus {case.case_code} telah dibuka kembali dan dicatat di timeline.")
        except (ValidationError, PermissionDenied) as exc:
            msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            messages.error(request, msg)
        return redirect("cases:detail", case_id=case.id)

    allowed_next = [
        (code, label)
        for code, label in FollowUpCase.Status.choices
        if code in ALLOWED_TRANSITIONS.get(case.status, set())
    ]
    school_support_authorizations = (
        case.school_support_authorizations.select_related("authorized_by", "assigned_school_counselor")
        .order_by("-created_at")
    )
    today = timezone.localdate()
    school_counselors = (
        User.objects.filter(
            role=User.Role.GURU,
            approval_status=User.ApprovalStatus.APPROVED,
            is_active=True,
        )
        .filter(
            Q(assigned_school=case.school)
            | Q(
                school_memberships__school=case.school,
                school_memberships__active_to__isnull=True,
            )
            | Q(
                school_memberships__school=case.school,
                school_memberships__active_to__gte=today,
            )
        )
        .distinct()
        .order_by("full_name")
    )
    return render(
        request,
        "cases/detail.html",
        {
            "case": case,
            "allowed_next_statuses": allowed_next,
            "closable_statuses": [
                (c, lbl) for c, lbl in allowed_next if c in {FollowUpCase.Status.COMPLETED, FollowUpCase.Status.CLOSED}
            ],
            "activity_choices": FollowUpRecord.ActivityType.choices,
            "visibility_choices": Visibility.choices,
            "today_str": timezone.localdate().strftime("%Y-%m-%d"),
            "staff_list": _approved_staff_qs(),
            "school_support_authorizations": school_support_authorizations,
            "school_counselors": school_counselors,
            "priority_options": [
                (FollowUpCase.Priority.ROUTINE, "Rutin"),
                (FollowUpCase.Priority.PRIORITY, "Prioritas"),
                (FollowUpCase.Priority.URGENT, "Mendesak"),
            ],
            "active_nav": "cases_list",
        },
    )


@require_roles(*STAFF_ROLES)
def case_timeline(request, case_id):
    case = get_object_or_404(FollowUpCase.objects.select_related("participant", "school"), id=case_id)
    events = get_case_timeline(user=request.user, case=case)
    return render(
        request,
        "cases/timeline.html",
        {"case": case, "events": events, "active_nav": "cases_list"},
    )


@require_roles(*STAFF_ROLES)
def case_assignments(request):
    if request.method == "POST":
        case = get_object_or_404(FollowUpCase, id=request.POST.get("case_id"))
        staff_id = request.POST.get("staff_id")
        staff = get_object_or_404(User, id=staff_id) if staff_id else None
        try:
            assign_case_staff(
                actor=request.user,
                case=case,
                new_staff=staff,
                notes=request.POST.get("notes", ""),
            )
            messages.success(request, f"Penugasan {case.case_code} disimpan.")
        except (ValidationError, PermissionDenied) as exc:
            messages.error(request, str(exc))
        return redirect("cases:assignments")

    unassigned = search_cases(user=request.user, unassigned_only=True).exclude(
        status__in=[FollowUpCase.Status.COMPLETED, FollowUpCase.Status.CLOSED, FollowUpCase.Status.CANCELLED]
    )
    my_cases = search_cases(user=request.user, assigned_staff_id=str(request.user.id))
    all_active = search_cases(user=request.user).exclude(
        status__in=[FollowUpCase.Status.COMPLETED, FollowUpCase.Status.CLOSED, FollowUpCase.Status.CANCELLED]
    )[:50]
    return render(
        request,
        "cases/assignments.html",
        {
            "unassigned_cases": unassigned,
            "my_cases": my_cases,
            "all_active_cases": all_active,
            "staff_list": _approved_staff_qs(),
            "active_nav": "cases_assignments",
        },
    )


@require_roles(*STAFF_ROLES)
def referral_tracking(request):
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "create_referral":
                case = get_object_or_404(FollowUpCase, id=request.POST.get("case_id"))
                ref_date, _ = parse_flexible_date(request.POST.get("referral_date"))
                ref = create_referral(
                    actor=request.user,
                    case=case,
                    destination_facility=request.POST.get("destination_facility", ""),
                    referral_reason=request.POST.get("referral_reason", ""),
                    referral_date=ref_date,
                    referring_facility=request.POST.get("referring_facility", "Puskesmas Kecamatan Cilandak"),
                    status=request.POST.get("status", ReferralRecord.Status.PREPARING),
                )
                messages.success(request, f"Rujukan {ref.referral_code} berhasil dicatat.")
            elif action == "update_referral":
                ref = get_object_or_404(ReferralRecord, id=request.POST.get("referral_id"))
                ret_date, _ = parse_flexible_date(request.POST.get("return_visit_date"))
                update_referral_status(
                    actor=request.user,
                    referral=ref,
                    new_status=request.POST.get("new_status", ""),
                    follow_up_result=request.POST.get("follow_up_result", ""),
                    return_visit_date=ret_date,
                    mark_family_contacted=request.POST.get("mark_family_contacted") == "yes",
                    mark_facility_received=request.POST.get("mark_facility_received") == "yes",
                )
                messages.success(request, f"Status rujukan {ref.referral_code} diperbarui.")
        except (ValidationError, PermissionDenied) as exc:
            msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            messages.error(request, msg)
        return redirect("cases:referrals")

    referrals = ReferralRecord.objects.select_related(
        "case", "case__participant", "case__school", "responsible_staff"
    ).all()
    status_filter = request.GET.get("status", "")
    if status_filter:
        referrals = referrals.filter(status=status_filter)
    page_obj = Paginator(referrals, 25).get_page(request.GET.get("page"))

    case_q = (request.GET.get("case_q") or "").strip()
    active_cases_qs = search_cases(user=request.user, query=case_q).filter(is_archived=False)[:50]

    return render(
        request,
        "cases/referrals.html",
        {
            "page_obj": page_obj,
            "cases": active_cases_qs,
            "case_q": case_q,
            "status_choices": ReferralRecord.Status.choices,
            "selected_status": status_filter,
            "active_nav": "cases_referrals",
        },
    )


@require_roles(*STAFF_ROLES)
def case_search(request):
    date_from, _ = parse_flexible_date(request.GET.get("date_from"))
    date_to, _ = parse_flexible_date(request.GET.get("date_to"))
    scr_date, _ = parse_flexible_date(request.GET.get("screening_date"))
    qs = search_cases(
        user=request.user,
        query=request.GET.get("q", ""),
        school_id=request.GET.get("school", ""),
        period_id=request.GET.get("period", ""),
        school_year=request.GET.get("school_year", ""),
        status=request.GET.get("status", ""),
        priority=request.GET.get("priority", ""),
        assigned_staff_id=request.GET.get("staff", ""),
        referral_status=request.GET.get("referral_status", ""),
        has_followup=request.GET.get("has_followup", ""),
        date_from=date_from,
        date_to=date_to,
        screening_date=scr_date,
        month=request.GET.get("month", ""),
        quarter=request.GET.get("quarter", ""),
        semester=request.GET.get("semester", ""),
        year=request.GET.get("year", ""),
    )
    page_obj = Paginator(qs, 25).get_page(request.GET.get("page"))
    return render(
        request,
        "cases/search.html",
        {
            "page_obj": page_obj,
            "schools": School.objects.filter(active=True),
            "periods": ReportingPeriod.objects.all(),
            "staff_list": _approved_staff_qs(),
            "status_choices": FollowUpCase.Status.choices,
            "priority_choices": FollowUpCase.Priority.choices,
            "referral_choices": ReferralRecord.Status.choices,
            "params": request.GET,
            "active_nav": "cases_search",
        },
    )


@require_roles(*STAFF_ROLES)
def case_export_view(request):
    can_export_sensitive = request.user.role in {User.Role.ADMIN, User.Role.PJ_KESWA}
    if request.method == "POST":
        date_from, _ = parse_flexible_date(request.POST.get("date_from"))
        date_to, _ = parse_flexible_date(request.POST.get("date_to"))
        school_id = request.POST.get("school", "")
        period_id = request.POST.get("period", "")
        status = request.POST.get("status", "")
        staff_id = request.POST.get("staff", "")
        export_format = request.POST.get("export_format", "csv")
        selected_cols = request.POST.getlist("columns")
        include_sensitive = request.POST.get("include_sensitive") == "yes"
        justification = request.POST.get("justification", "")

        qs = search_cases(
            user=request.user,
            school_id=school_id,
            period_id=period_id,
            status=status,
            assigned_staff_id=staff_id,
            date_from=date_from,
            date_to=date_to,
        )
        try:
            payload, content_type, filename = export_cases_dataset(
                actor=request.user,
                cases_qs=qs,
                export_format=export_format,
                selected_columns=selected_cols or None,
                include_sensitive=include_sensitive,
                justification=justification,
                filters_applied={
                    "school": school_id,
                    "period": period_id,
                    "status": status,
                    "staff": staff_id,
                    "date_from": request.POST.get("date_from", ""),
                    "date_to": request.POST.get("date_to", ""),
                },
            )
            resp = HttpResponse(payload, content_type=content_type)
            resp["Content-Disposition"] = f'attachment; filename="{filename}"'
            return resp
        except (ValidationError, PermissionDenied) as exc:
            msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
            messages.error(request, msg)
            return redirect("cases:export")

    return render(
        request,
        "cases/export.html",
        {
            "schools": School.objects.filter(active=True),
            "periods": ReportingPeriod.objects.all(),
            "staff_list": _approved_staff_qs(),
            "status_choices": FollowUpCase.Status.choices,
            "standard_columns": STANDARD_COLUMNS,
            "sensitive_columns": SENSITIVE_COLUMNS,
            "can_export_sensitive": can_export_sensitive,
            "active_nav": "cases_export",
        },
    )


@require_roles(User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
def authorize_school_support_view(request, case_id):
    """P09-09: Puskesmas HTTP view to authorize Guru BK / school mentoring per Buku Saku Kemenkes 2026 hal. 7."""
    from apps.cases.services import authorize_school_support

    case = get_object_or_404(FollowUpCase, id=case_id)
    if request.method != "POST":
        return redirect("cases:detail", case_id=case.id)
    try:
        counselor_id = (request.POST.get("assigned_school_counselor_id") or "").strip()
        counselor = User.objects.filter(id=counselor_id).first() if counselor_id else None
        authorize_school_support(
            actor=request.user,
            case=case,
            guru_bk_trained_by_puskesmas=request.POST.get("guru_bk_trained_by_puskesmas") in {"1", "true", "on", "yes"},
            puskesmas_feasibility_assessed=request.POST.get("puskesmas_feasibility_assessed") in {"1", "true", "on", "yes"},
            school_capacity_verified=request.POST.get("school_capacity_verified") in {"1", "true", "on", "yes"},
            assigned_school_counselor=counselor,
            sanitized_guidance_notes=request.POST.get("sanitized_guidance_notes", ""),
        )
        messages.success(request, f"Otorisasi pendampingan Guru BK untuk {case.case_code} berhasil diterbitkan.")
    except (ValidationError, PermissionDenied) as exc:
        msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
        messages.error(request, msg)
    return redirect("cases:detail", case_id=case.id)


@require_roles(User.Role.GURU, User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
def return_school_support_view(request, auth_id):
    """P09-09: Guru BK / Puskesmas HTTP view to record return referral from school mentoring back to Puskesmas."""
    from apps.cases.models import SchoolSupportAuthorization
    from apps.cases.services import return_school_support_to_puskesmas

    auth = get_object_or_404(SchoolSupportAuthorization.objects.select_related("case", "school"), id=auth_id)
    if request.method != "POST":
        return redirect("accounts:guru_risiko" if request.user.role == User.Role.GURU else "cases:detail", **({} if request.user.role == User.Role.GURU else {"case_id": auth.case_id}))
    try:
        return_school_support_to_puskesmas(
            actor=request.user,
            authorization=auth,
            reason=request.POST.get("return_referral_reason", ""),
        )
        messages.success(request, f"Rujukan kembali ke Puskesmas untuk {auth.case.case_code} berhasil dicatat.")
    except ValidationError as exc:
        msg = "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc)
        messages.error(request, msg)
    if request.user.role == User.Role.GURU:
        return redirect("accounts:guru_risiko")
    return redirect("cases:detail", case_id=auth.case_id)
