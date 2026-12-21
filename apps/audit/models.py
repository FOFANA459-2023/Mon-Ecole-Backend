from django.conf import settings
from django.db import models


class AuditLog(models.Model):
    """Append-only record of who did what, when, from where — and what changed."""

    school = models.ForeignKey(
        "schools.School", null=True, blank=True, on_delete=models.PROTECT, related_name="audit_logs"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="audit_logs"
    )
    action = models.CharField(max_length=40)
    module = models.CharField(max_length=40, blank=True)
    entity_type = models.CharField(max_length=60, blank=True)
    entity_id = models.CharField(max_length=64, blank=True)
    summary = models.CharField(max_length=255, blank=True)
    old_values = models.JSONField(null=True, blank=True)
    new_values = models.JSONField(null=True, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=255, blank=True)
    # Worked out when the entry is written; entries from before these fields are filled in when read.
    device = models.CharField(max_length=150, blank=True, help_text="Model, system and browser.")
    city = models.CharField(max_length=100, blank=True, help_text="Approximate, from the IP address.")
    country = models.CharField(max_length=2, blank=True, help_text="Two-letter country code.")
    request_id = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["school", "-created_at"], name="audit_school_created_idx"),
            models.Index(fields=["school", "entity_type", "entity_id"], name="audit_school_entity_idx"),
            models.Index(fields=["school", "action"], name="audit_school_action_idx"),
        ]

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} {self.action} {self.entity_type}#{self.entity_id}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError("Audit log entries cannot be modified.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Audit log entries cannot be deleted.")
