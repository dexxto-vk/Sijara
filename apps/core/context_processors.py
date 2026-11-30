"""Shared context processors for authenticated shell (reporting period, notifications, & simulation banner)."""
from django.db.utils import OperationalError, ProgrammingError
from django.utils import timezone

from apps.accounts.models import User


def shell_context(request):
    ctx = {
        "current_reporting_period": f"Tahun {timezone.localdate().year}",
        "nav_pending_approvals": 0,
        "nav_unread_notifications": 0,
        "simulation_warning": "",
    }
    user = getattr(request, "user", None)
    if user and getattr(user, "is_authenticated", False):
        if getattr(user, "is_admin_role", False):
            ctx["nav_pending_approvals"] = User.objects.filter(
                approval_status=User.ApprovalStatus.PENDING
            ).count()
        if getattr(user, "is_puskesmas_staff", False):
            try:
                from apps.notifications.models import Notification

                ctx["nav_unread_notifications"] = Notification.objects.filter(
                    recipient=user, is_read=False
                ).count()
            except (OperationalError, ProgrammingError):
                pass
        try:
            from apps.screening.selectors import SIMULATION_WARNING_TEXT, has_simulation_active_algorithm

            if has_simulation_active_algorithm():
                ctx["simulation_warning"] = SIMULATION_WARNING_TEXT
        except (OperationalError, ProgrammingError):
            pass
    return ctx
