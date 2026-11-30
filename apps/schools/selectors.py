"""Query selectors enforcing school-level isolation."""
from django.db.models import Q, QuerySet
from django.utils import timezone

from apps.schools.models import School, SchoolMembership


def authorized_school_ids(user) -> list:
    """Return school IDs accessible to a Guru account (currently active memberships)."""
    if not user or not getattr(user, "is_authenticated", False):
        return []
    if user.is_puskesmas_staff:
        return list(School.objects.filter(active=True).values_list("id", flat=True))
    today = timezone.localdate()
    return list(
        SchoolMembership.objects.filter(user=user, active_from__lte=today)
        .filter(Q(active_to__isnull=True) | Q(active_to__gte=today))
        .values_list("school_id", flat=True)
    )


def visible_schools(user) -> QuerySet[School]:
    """QuerySet of schools strictly scoped by user role."""
    if not user or not user.is_authenticated or not user.is_approved:
        return School.objects.none()
    if user.is_puskesmas_staff:
        return School.objects.filter(active=True).prefetch_related("aliases")
    return School.objects.filter(id__in=authorized_school_ids(user), active=True)
