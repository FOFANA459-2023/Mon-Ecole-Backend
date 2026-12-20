from typing import ClassVar

from django.contrib.auth.models import AbstractUser
from django.contrib.auth.models import UserManager as DjangoUserManager
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.models import TimeStampedModel

from .permissions_registry import ALL_CODES, DIRECTOR, PARENT, STUDENT, STUDENT_CODES

# Accounts without an email address (students) get a unique placeholder: nothing is ever sent to it.
PLACEHOLDER_DOMAIN = "student.mon-ecole.invalid"


class UserManager(DjangoUserManager):
    def create_superuser(self, username, email=None, password=None, **extra_fields):
        # The platform owner is created from the command line (createsuperuser): no invitation email to
        # confirm, so the address counts as confirmed.
        extra_fields.setdefault("email_verified_at", timezone.now())
        return super().create_superuser(username, email, password, **extra_fields)


class User(AbstractUser):
    class Language(models.TextChoices):
        FRENCH = "fr", _("French")
        ENGLISH = "en", _("English")

    email = models.EmailField(_("email address"))
    phone = models.CharField(max_length=30, blank=True)
    language = models.CharField(max_length=2, choices=Language.choices, default=Language.FRENCH)
    must_change_password = models.BooleanField(default=False)
    # Invited accounts: signing in is refused until the email is confirmed with the link we sent, and the
    # temporary password in that email stops working after `invitation_expires_at`.
    email_verified_at = models.DateTimeField(null=True, blank=True)
    invitation_expires_at = models.DateTimeField(null=True, blank=True)

    REQUIRED_FIELDS = ["email"]

    objects: ClassVar[UserManager] = UserManager()

    class Meta:
        constraints = [models.UniqueConstraint(Lower("email"), name="uniq_user_email_ci")]

    def save(self, *args, **kwargs):
        self.email = (self.email or "").strip().lower()
        super().save(*args, **kwargs)

    @property
    def full_name(self) -> str:
        return self.get_full_name() or self.email

    @property
    def has_real_email(self) -> bool:
        return bool(self.email) and not self.email.endswith(f"@{PLACEHOLDER_DOMAIN}")


class Role(TimeStampedModel):
    """A named set of permission codes, defined per school."""

    school = models.ForeignKey("schools.School", on_delete=models.CASCADE, related_name="roles")
    key = models.SlugField(max_length=40, blank=True, help_text="Set for built-in roles.")
    name = models.CharField(max_length=100)
    description = models.CharField(max_length=255, blank=True)
    is_system = models.BooleanField(default=False)
    permissions = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["school", "name"], name="uniq_role_school_name"),
            models.UniqueConstraint(
                fields=["school", "key"], condition=~models.Q(key=""), name="uniq_role_school_key"
            ),
        ]

    def __str__(self):
        return self.name

    @property
    def is_director(self) -> bool:
        return self.key == DIRECTOR

    def clean(self):
        unknown = set(self.permissions) - ALL_CODES
        if unknown:
            raise ValidationError({"permissions": f"Unknown permission codes: {', '.join(sorted(unknown))}"})


class MembershipQuerySet(models.QuerySet):
    def students(self):
        return self.filter(roles__key=STUDENT)

    def parents(self):
        return self.filter(roles__key=PARENT)

    def parents_only(self):
        """Parents who do not also work at the school."""
        jobs = Role.objects.filter(memberships=models.OuterRef("pk")).exclude(key=PARENT)
        return self.parents().filter(~models.Exists(jobs))

    def staff(self):
        """Everyone who is there neither as a student nor only as a parent."""
        parents = Membership.objects.parents_only().values("pk")
        return self.exclude(roles__key=STUDENT).exclude(pk__in=parents)


class Membership(TimeStampedModel):
    """Links a user to a school, with the roles they hold there."""

    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="memberships")
    school = models.ForeignKey("schools.School", on_delete=models.CASCADE, related_name="memberships")
    roles = models.ManyToManyField(Role, related_name="memberships", blank=True)
    is_active = models.BooleanField(default=True)

    objects = MembershipQuerySet.as_manager()

    class Meta:
        ordering = ["user__last_name", "user__first_name"]
        constraints = [models.UniqueConstraint(fields=["user", "school"], name="uniq_membership_user_school")]

    def __str__(self):
        return f"{self.user} @ {self.school}"

    @property
    def is_student(self) -> bool:
        return any(role.key == STUDENT for role in self.roles.all())

    @property
    def is_parent(self) -> bool:
        return any(role.key == PARENT for role in self.roles.all())

    @property
    def is_parent_only(self) -> bool:
        return {role.key for role in self.roles.all()} == {PARENT}

    def permission_codes(self) -> frozenset[str]:
        if self.is_student:
            return STUDENT_CODES
        codes: set[str] = set()
        for role in self.roles.all():
            if role.key == PARENT:
                continue
            codes.update(ALL_CODES if role.is_director else role.permissions)
        return frozenset(codes & ALL_CODES)
