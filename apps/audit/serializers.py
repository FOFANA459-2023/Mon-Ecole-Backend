from rest_framework import serializers

from .devices import describe_device
from .models import AuditLog
from .places import locate


class AuditLogSerializer(serializers.ModelSerializer):
    user_name = serializers.SerializerMethodField()
    device = serializers.SerializerMethodField()
    city = serializers.SerializerMethodField(help_text="Approximate, from the IP address.")
    country = serializers.SerializerMethodField(help_text="Two-letter country code.")

    class Meta:
        model = AuditLog
        fields = [
            "id",
            "action",
            "module",
            "entity_type",
            "entity_id",
            "summary",
            "old_values",
            "new_values",
            "user",
            "user_name",
            "ip",
            "user_agent",
            "device",
            "city",
            "country",
            "request_id",
            "created_at",
        ]
        read_only_fields = fields

    def get_user_name(self, obj) -> str:
        return obj.user.get_full_name() or obj.user.email if obj.user else ""

    def get_device(self, obj) -> str:
        return obj.device or describe_device(obj.user_agent)

    def get_city(self, obj) -> str:
        return obj.city if obj.country else locate(obj.ip).city

    def get_country(self, obj) -> str:
        return obj.country or locate(obj.ip).country
