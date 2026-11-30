"""Backend RBAC decorators enforced before any query or view logic executes."""
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseNotAllowed


def require_roles(*allowed_roles, read_only: bool = False):
    """Ensure user is authenticated, active, approved, and holds an allowed role."""

    def decorator(view_func):
        @login_required
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            user = request.user
            if not getattr(user, "is_approved", False):
                raise PermissionDenied("Akun belum disetujui oleh Administrator.")
            if user.role not in allowed_roles:
                raise PermissionDenied("Anda tidak memiliki kewenangan mengakses halaman ini.")
            if read_only and request.method not in {"GET", "HEAD"}:
                return HttpResponseNotAllowed(["GET", "HEAD"])
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator
