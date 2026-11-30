"""Services for creating and managing non-clinical in-app notifications."""
import datetime

from django.utils import timezone

from apps.accounts.models import User
from apps.notifications.models import Notification


def notify_user(
    *,
    recipient: User | None,
    category: str,
    title: str,
    message: str,
    related_case_code: str = "",
    action_url: str = "",
) -> Notification | None:
    if recipient is None or not recipient.is_active or not recipient.is_approved:
        return None
    if recipient.is_guru_role:
        return None
    return Notification.objects.create(
        recipient=recipient,
        category=category,
        title=title[:160],
        message=message[:300],
        related_case_code=related_case_code[:32],
        action_url=action_url[:255],
    )


def notify_role(
    *,
    role: str,
    category: str,
    title: str,
    message: str,
    related_case_code: str = "",
    action_url: str = "",
    exclude_user: User | None = None,
) -> int:
    qs = User.objects.filter(
        role=role,
        approval_status=User.ApprovalStatus.APPROVED,
        is_active=True,
    )
    if exclude_user is not None:
        qs = qs.exclude(id=exclude_user.id)
    count = 0
    for u in qs:
        if notify_user(
            recipient=u,
            category=category,
            title=title,
            message=message,
            related_case_code=related_case_code,
            action_url=action_url,
        ):
            count += 1
    return count


def mark_notification_read(*, user: User, notification_id) -> bool:
    updated = Notification.objects.filter(id=notification_id, recipient=user, is_read=False).update(
        is_read=True, read_at=timezone.now()
    )
    return updated > 0


def mark_all_read(*, user: User) -> int:
    return Notification.objects.filter(recipient=user, is_read=False).update(
        is_read=True, read_at=timezone.now()
    )


def sync_due_followup_reminders(*, user: User) -> int:
    """Create non-duplicate in-app reminders for cases with due or upcoming (<=3 days) follow-up dates."""
    if not user.is_puskesmas_staff:
        return 0
    from apps.cases.models import FollowUpCase

    today = timezone.localdate()
    upcoming_limit = today + datetime.timedelta(days=3)
    active_cases = FollowUpCase.objects.filter(
        assigned_staff=user,
        next_follow_up_date__isnull=False,
        next_follow_up_date__lte=upcoming_limit,
    ).exclude(
        status__in=[
            FollowUpCase.Status.COMPLETED,
            FollowUpCase.Status.CLOSED,
            FollowUpCase.Status.CANCELLED,
        ]
    )
    created = 0
    for c in active_cases:
        is_due = c.next_follow_up_date <= today
        cat = Notification.Category.FOLLOW_UP_DUE if is_due else Notification.Category.FOLLOW_UP_UPCOMING
        already = Notification.objects.filter(
            recipient=user,
            related_case_code=c.case_code,
            category=cat,
            created_at__date=today,
        ).exists()
        if already:
            continue
        date_str = c.next_follow_up_date.strftime("%d/%m/%Y")
        title = f"Pengingat Tindak Lanjut {c.case_code}"
        msg = (
            f"Jadwal tindak lanjut kasus {c.case_code} jatuh tempo pada {date_str}."
            if is_due
            else f"Jadwal tindak lanjut kasus {c.case_code} dijadwalkan pada {date_str}."
        )
        notify_user(
            recipient=user,
            category=cat,
            title=title,
            message=msg,
            related_case_code=c.case_code,
            action_url=f"/kasus/{c.id}/",
        )
        created += 1
    return created
