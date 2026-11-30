"""Views for In-App Notification Center (healthcare staff only, non-clinical previews)."""
from django.contrib import messages
from django.shortcuts import redirect, render

from apps.accounts.models import User
from apps.accounts.permissions import require_roles
from apps.notifications.models import Notification
from apps.notifications.services import mark_all_read, mark_notification_read, sync_due_followup_reminders


@require_roles(User.Role.ADMIN, User.Role.PJ_KESWA, User.Role.NAKES)
def notification_center(request):
    sync_due_followup_reminders(user=request.user)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "mark_read":
            mark_notification_read(user=request.user, notification_id=request.POST.get("notification_id"))
        elif action == "mark_all_read":
            cnt = mark_all_read(user=request.user)
            messages.info(request, f"{cnt} notifikasi ditandai telah dibaca.")
        return redirect("notifications:center")

    notifications = Notification.objects.filter(recipient=request.user)[:60]
    unread_count = Notification.objects.filter(recipient=request.user, is_read=False).count()
    return render(
        request,
        "notifications/center.html",
        {
            "notifications": notifications,
            "unread_count": unread_count,
            "active_nav": "notifications",
        },
    )
