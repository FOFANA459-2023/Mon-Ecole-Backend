"""The help desk for people who cannot sign in: the IT staff of a school (and its Director) see who has an
account and whether it works, and hand over a new temporary password. Nothing else of anyone's record."""

from typing import Any

from django.db.models import Count, Q
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.academics.models import ClassGroup
from apps.accounts import services as accounts
from apps.accounts.models import Membership
from apps.accounts.permissions_registry import STUDENT
from apps.core.permissions import HasSchoolPermission
from apps.enrollments.models import Enrollment

from . import services
from .models import Student
from .serializers import ClassLoginsResultSerializer, ClassLoginsSerializer

STATUSES = ["active", "temporary", "expired", "unconfirmed", "suspended"]


class SignInSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    is_student = serializers.BooleanField()
    roles = serializers.ListField(child=serializers.CharField())
    class_name = serializers.CharField(help_text="A student's class.")
    login = serializers.CharField(help_text="What the person types to sign in: a username or an email.")
    status = serializers.ChoiceField(
        choices=STATUSES,
        help_text="temporary: a temporary password they have not replaced yet; expired: it is no longer "
        "valid; unconfirmed: the invitation email was never opened.",
    )
    last_login = serializers.DateTimeField(allow_null=True)
    blocked = serializers.ChoiceField(
        choices=["", *accounts.RESET_REFUSALS],
        help_text="Why this person's password cannot be reset here; empty when it can.",
    )


class NewPasswordSerializer(serializers.Serializer):
    """Shown once: the temporary password is not stored anywhere readable."""

    name = serializers.CharField()
    login = serializers.CharField()
    temporary_password = serializers.CharField()


class SignInClassSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    students = serializers.IntegerField()
    missing = serializers.IntegerField(help_text="Students of the class without a sign-in.")


def login_name(user) -> str:
    return user.email if user.has_real_email else user.username


def account_status(membership: Membership) -> str:
    if not membership.is_active or not membership.user.is_active:
        return "suspended"
    state = accounts.invitation_status(membership.user)
    if state == "pending":
        return "temporary" if membership.user.email_verified_at else "unconfirmed"
    return state


class SignInViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    permission_classes = [IsAuthenticated, HasSchoolPermission]
    required_permissions = {"*": ["users.support"]}
    serializer_class = SignInSerializer
    search_fields = ["user__first_name", "user__last_name", "user__username", "user__email"]
    ordering = ["user__last_name", "user__first_name", "id"]
    filterset_class = None

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Membership.objects.none()
        queryset = (
            Membership.objects.filter(school=self.request.school)
            .select_related("user", "school")
            .prefetch_related("roles")
        )
        students = Membership.objects.filter(school=self.request.school, roles__key=STUDENT).values("id")
        who = self.request.query_params.get("who")
        if who == "students":
            queryset = queryset.filter(id__in=students)
        elif who == "staff":
            queryset = queryset.exclude(id__in=students)
        return queryset

    def _rows(self, memberships: list[Membership]) -> list[dict[str, Any]]:
        classes = {
            e.student.user_id: e.class_group.name
            for e in Enrollment.objects.filter(
                school=self.request.school,  # type: ignore[attr-defined]
                status=Enrollment.Status.ACTIVE,
                student__user__in=[m.user_id for m in memberships if m.is_student],
            )
            .select_related("student", "class_group")
            .order_by("academic_year__start_date")
        }
        refusals = accounts.reset_refusals(memberships, request=self.request)
        return [
            {
                "id": m.pk,
                "name": m.user.full_name,
                "is_student": m.is_student,
                "roles": [role.name for role in m.roles.all()],
                "class_name": classes.get(m.user_id, ""),
                "login": login_name(m.user),
                "status": account_status(m),
                "last_login": m.user.last_login,
                "blocked": refusals.get(m.pk, ""),
            }
            for m in memberships
        ]

    @extend_schema(parameters=[OpenApiParameter("who", str, enum=["students", "staff"])])
    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        return self.get_paginated_response(SignInSerializer(self._rows(list(page)), many=True).data)

    @extend_schema(request=None, responses=NewPasswordSerializer)
    @action(detail=True, methods=["post"], url_path="new-password")
    def new_password(self, request, pk=None):
        """A temporary password made by the system, shown only in this answer. The person is signed out
        everywhere and chooses their own password at the next sign-in."""
        membership = self.get_object()
        password = accounts.generate_temporary_password()
        validity = services.STUDENT_LOGIN_VALIDITY if membership.is_student else accounts.INVITATION_VALIDITY
        accounts.reset_password(membership, password, validity=validity, request=request)
        user = membership.user
        return Response(
            NewPasswordSerializer(
                {"name": user.full_name, "login": login_name(user), "temporary_password": password}
            ).data
        )

    @extend_schema(responses=SignInClassSerializer(many=True))
    @action(detail=False, pagination_class=None)
    def classes(self, request):
        """The current year's classes, with how many students still have no sign-in."""
        enrolled = Q(enrollments__status="active", enrollments__student__status=Student.Status.ACTIVE)
        classes = (
            ClassGroup.objects.filter(school=request.school, academic_year__is_current=True)
            .annotate(
                students=Count("enrollments", filter=enrolled),
                missing=Count("enrollments", filter=enrolled & Q(enrollments__student__user__isnull=True)),
            )
            .order_by("level__order", "name")
        )
        return Response(SignInClassSerializer(classes, many=True).data)

    @extend_schema(request=ClassLoginsSerializer, responses=ClassLoginsResultSerializer)
    @action(detail=False, methods=["post"], url_path="class-logins")
    def class_logins(self, request):
        """Sign-ins for the students of a class who have none: call again while `remaining` is above zero."""
        serializer = ClassLoginsSerializer(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        result = services.give_class_logins(
            Student.objects.filter(school=request.school),
            serializer.validated_data["class_group"],
            request=request,
        )
        return Response(ClassLoginsResultSerializer(result).data)
