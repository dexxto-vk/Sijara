"""Shared context processors for authenticated shell (reporting period & notifications)."""
from django.utils import timezone
from apps.accounts.models import User


def shell_context(request):
    ctx = {
        "current_reporting_period": f"Tahun {timezone.localdate().year}",
        "nav_pending_approvals": 0,
    }
    user = getattr(request, "user", None)
    if user and getattr(user, "is_authenticated", False) and getattr(user, "is_admin_role", False):
        ctx["nav_pending_approvals"] = User.objects.filter(
            approval_status=User.ApprovalStatus.PENDING
        ).count()
    return ctx
