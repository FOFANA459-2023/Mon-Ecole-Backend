from django.contrib import admin

from .models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = [
        "created_at",
        "school",
        "user",
        "action",
        "module",
        "entity_type",
        "entity_id",
        "summary",
        "device",
        "city",
    ]
    list_filter = ["action", "module", "school"]
    search_fields = ["summary", "entity_id", "user__email"]
    date_hierarchy = "created_at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
