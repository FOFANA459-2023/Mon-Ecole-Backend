"""The parent portal: view only, one's own children only. Anyone else's child is "not found"."""

from drf_spectacular.utils import extend_schema
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.permissions import HasSchoolPermission
from apps.learning.selectors import enrollment_results
from apps.learning.serializers import MyResultsSerializer
from apps.people import pdf
from apps.people.models import Student

from . import selectors
from .serializers import (
    ChildAttendanceSerializer,
    ChildHomeworkSerializer,
    ChildSerializer,
    StudentCardSerializer,
)

NO_ATTENDANCE = {"present": 0, "absent": 0, "late": 0, "excused": 0, "days": 0, "events": []}


def card_pdf(request, student: Student):
    return pdf.pdf_response(
        pdf.student_cards_pdf(request.school, [student]), f"carte-{student.student_number}.pdf"
    )


class ChildViewSet(viewsets.GenericViewSet):
    """The children of the signed-in parent."""

    queryset = Student.objects.none()
    serializer_class = ChildSerializer
    pagination_class = None
    filter_backends = []
    permission_classes = [IsAuthenticated, HasSchoolPermission]
    # Any member may ask: someone who is nobody's parent simply has no children here.
    required_permissions: dict[str, list[str]] = {"*": []}
    parent_access = frozenset({"*"})

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Student.objects.none()
        return selectors.my_children(self.request)

    @extend_schema(responses=ChildSerializer(many=True))
    def list(self, request):
        rows = selectors.child_cards(request)
        return Response(ChildSerializer(rows, many=True, context=self.get_serializer_context()).data)

    @extend_schema(responses=ChildAttendanceSerializer)
    @action(detail=True)
    def attendance(self, request, pk=None):
        totals = selectors.attendance(self.get_object()) or NO_ATTENDANCE
        return Response(ChildAttendanceSerializer(totals).data)

    @extend_schema(responses=MyResultsSerializer)
    @action(detail=True)
    def results(self, request, pk=None):
        """Published marks only, as the student sees them."""
        enrollment = selectors.enrollment_of(self.get_object())
        return Response(MyResultsSerializer(enrollment_results(enrollment)).data)

    @extend_schema(responses=ChildHomeworkSerializer(many=True))
    @action(detail=True)
    def homework(self, request, pk=None):
        student = self.get_object()
        rows = selectors.homework(student, selectors.enrollment_of(student))
        return Response(ChildHomeworkSerializer(rows, many=True).data)

    @extend_schema(responses={(200, "application/pdf"): bytes})
    @action(detail=True)
    def card(self, request, pk=None):
        return card_pdf(request, self.get_object())


class _MyCardView(APIView):
    permission_classes = [IsAuthenticated, HasSchoolPermission]
    required_permissions: dict[str, list[str]] = {"get": ["learning.view"]}
    student_access = frozenset({"get"})

    def student(self) -> Student:
        student = (
            Student.objects.select_related("school")
            .filter(school=self.request.school, user=self.request.user)  # type: ignore[attr-defined]
            .first()
        )
        if student is None:
            raise NotFound()
        return student


class MyCardView(_MyCardView):
    """The signed-in student's ID card."""

    @extend_schema(responses=StudentCardSerializer)
    def get(self, request):
        student = self.student()
        row = selectors.card(student, selectors.enrollment_of(student))
        return Response(StudentCardSerializer(row, context={"request": request}).data)


class MyCardPdfView(_MyCardView):
    """The signed-in student's ID card, to print."""

    @extend_schema(responses={(200, "application/pdf"): bytes})
    def get(self, request):
        return card_pdf(request, self.student())
