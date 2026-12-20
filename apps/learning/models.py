"""The classroom online: homework and the forum teachers and students share.

A "course" is not a table of its own: it is a subject taught in a class (academics.ClassSubject), so its
teacher, its students and its marks are always the school's own records.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.files import SchoolUploadPath
from apps.core.models import TenantScopedModel, TimeStampedModel

# Where one student stands with a homework (worked out, not stored).
HOMEWORK_STATUSES = ["todo", "late", "done"]


class Homework(TenantScopedModel):
    """Work a teacher sets to one class in one subject, for a date."""

    class_subject = models.ForeignKey(
        "academics.ClassSubject", on_delete=models.PROTECT, related_name="homework"
    )
    title = models.CharField(max_length=150)
    instructions = models.TextField(max_length=5000, blank=True)
    due_at = models.DateTimeField()
    online = models.BooleanField(
        default=True,
        help_text="Handed in here. Otherwise students hand it in class and only tick it as done.",
    )
    attachment = models.FileField(upload_to=SchoolUploadPath("homework"), blank=True)
    attachment_name = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["due_at", "id"]
        verbose_name = "homework"
        indexes = [models.Index(fields=["school", "class_subject", "due_at"], name="homework_course_due_idx")]

    def __str__(self):
        return self.title


class Submission(TenantScopedModel):
    """A student's work for one homework (or the tick that it is done, when it is handed in class)."""

    homework = models.ForeignKey(Homework, on_delete=models.CASCADE, related_name="submissions")
    student = models.ForeignKey("people.Student", on_delete=models.PROTECT, related_name="submissions")
    text = models.TextField(max_length=10000, blank=True)
    attachment = models.FileField(upload_to=SchoolUploadPath("submissions"), blank=True)
    attachment_name = models.CharField(max_length=200, blank=True)
    submitted_at = models.DateTimeField(default=timezone.now)
    feedback = models.TextField(max_length=2000, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["submitted_at"]
        verbose_name = "submission"
        constraints = [
            models.UniqueConstraint(fields=["homework", "student"], name="uniq_submission_student")
        ]

    def __str__(self):
        return f"{self.student} — {self.homework}"


class Topic(TenantScopedModel):
    """A question or discussion: in a course (its class and teachers), or open to the whole school."""

    class_subject = models.ForeignKey(
        "academics.ClassSubject",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="topics",
        help_text="Empty = the whole school's forum.",
    )
    title = models.CharField(max_length=150)
    body = models.TextField(max_length=5000)
    pinned = models.BooleanField(default=False)
    closed = models.BooleanField(default=False, help_text="No more replies.")
    last_activity_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-pinned", "-last_activity_at", "-id"]
        verbose_name = "forum topic"
        indexes = [
            models.Index(fields=["school", "class_subject", "-last_activity_at"], name="topic_recent_idx")
        ]

    def __str__(self):
        return self.title


class Reply(TimeStampedModel):
    topic = models.ForeignKey(Topic, on_delete=models.CASCADE, related_name="replies")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="forum_replies"
    )
    body = models.TextField(max_length=5000)
    is_answer = models.BooleanField(default=False, help_text=_("Marked as the answer to the question."))

    class Meta:
        ordering = ["created_at", "id"]
        verbose_name = "forum reply"

    def __str__(self):
        return f"Reply {self.pk}"
