"""The school's internal mail: from one user of the school to others of the same school, and nobody else.

Each message keeps who it was addressed to (`audiences`, as the sender chose it) and one row per person who
received it, decided when it was sent: someone who joins a class later does not see older messages.
"""

from django.conf import settings
from django.db import models

from apps.core.files import SchoolUploadPath
from apps.core.models import TimeStampedModel


class Message(TimeStampedModel):
    school = models.ForeignKey("schools.School", on_delete=models.CASCADE, related_name="+")
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="sent_messages"
    )
    thread = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="thread_messages",
        help_text="The first message of the conversation this one answers.",
    )
    subject = models.CharField(max_length=150)
    body = models.TextField(max_length=10000)
    audiences = models.JSONField(default=list)  # "To"
    cc = models.JSONField(default=list, blank=True)
    attachment = models.FileField(upload_to=SchoolUploadPath("messages"), blank=True)
    attachment_name = models.CharField(max_length=200, blank=True)
    # The sender moved it to "Deleted", then deleted it for good; those who received it keep it.
    sender_deleted_at = models.DateTimeField(null=True, blank=True)
    sender_purged_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["school", "sender", "-created_at"], name="message_sent_idx")]

    def __str__(self):
        return self.subject


class MessageRecipient(models.Model):
    message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name="recipients")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="received_messages"
    )
    read_at = models.DateTimeField(null=True, blank=True)
    flagged = models.BooleanField(default=False)
    archived_at = models.DateTimeField(null=True, blank=True)
    # "Deleted" is a folder one can restore from, until it is emptied.
    deleted_at = models.DateTimeField(null=True, blank=True)
    purged_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["message", "user"], name="uniq_message_recipient")]
        indexes = [models.Index(fields=["user", "read_at"], name="message_unread_idx")]

    def __str__(self):
        return f"{self.message_id} → {self.user_id}"


class MessageDraft(TimeStampedModel):
    """A message being written: its author's alone, and checked like any other only when it is sent."""

    class Mode(models.TextChoices):
        NEW = "new"
        REPLY = "reply"
        FORWARD = "forward"

    school = models.ForeignKey("schools.School", on_delete=models.CASCADE, related_name="+")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="message_drafts"
    )
    mode = models.CharField(max_length=10, choices=Mode.choices, default=Mode.NEW)
    # The message it answers or forwards.
    origin = models.ForeignKey(Message, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    to = models.JSONField(default=list, blank=True)
    cc = models.JSONField(default=list, blank=True)
    subject = models.CharField(max_length=150, blank=True)
    body = models.TextField(max_length=10000, blank=True)

    class Meta:
        ordering = ["-updated_at", "-id"]

    def __str__(self):
        return self.subject or f"Draft {self.pk}"
