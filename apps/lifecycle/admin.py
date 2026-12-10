"""Read-only Django Admin registration for append-only AuditEvent."""
from django.contrib import admin

from apps.lifecycle.models import AuditEvent


@admin.register(AuditEvent)
class AuditEventAdmin(admin.ModelAdmin):
    list_display = ("created_at", "action", "actor", "object_type", "object_id", "summary")
    list_filter = ("action", "object_type")
    search_fields = ("action", "object_id", "summary")
    readonly_fields = ("id", "actor", "action", "object_type", "object_id", "summary", "metadata", "created_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
