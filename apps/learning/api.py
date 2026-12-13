from django.db import transaction
from django.db.models import Count, Exists, OuterRef
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.academics.models import ClassSubject
from apps.academics.services import current_year
from apps.assessments.reportcards import student_results
from apps.core.permissions import HasSchoolPermission
from apps.core.viewsets import TenantModelViewSet
from apps.enrollments.models import Enrollment
from apps.people.directory import describe

from . import selectors, services
from .models import Homework, Reply, Submission, Topic
from .scoping import can_moderate, can_run_course, current_enrollment, visible_courses, visible_topics
from .serializers import (
    AgendaItemSerializer,
    AgendaRangeSerializer,
    CourseDetailSerializer,
    CourseSerializer,
    FeedbackSerializer,
    HomeworkSerializer,
    MyResultsSerializer,
    MySubmissionSerializer,
    ReplyInputSerializer,
    SubmissionRowSerializer,
    SubmitSerializer,
    TopicDetailSerializer,
    TopicSerializer,
)

VIEW = ["learning.view"]
MANAGE = ["learning.view", "learning.manage"]
YEAR = OpenApiParameter("academic_year", OpenApiTypes.INT, description="Staff only (default: current).")


def _year(request):
    raw = request.query_params.get("academic_year", "")
    return int(raw) if raw.isdigit() else getattr(current_year(request.school), "pk", None)


def _moment(value: str):
    try:
        moment = parse_datetime(value)
    except ValueError:
        return None
    if moment is None:
        return None
    return timezone.make_aware(moment) if timezone.is_naive(moment) else moment


def attachment_response(instance) -> FileResponse:
    """Always a download: these files come from other users, the browser must not open them in our pages."""
    if not instance.attachment:
        raise NotFound()
    return FileResponse(instance.attachment.open("rb"), as_attachment=True, filename=instance.attachment_name)


class CourseViewSet(viewsets.GenericViewSet):
    """Courses: the subjects of a class. A student sees theirs, a teacher those they teach or lead."""

    queryset = ClassSubject.objects.all()
    serializer_class = CourseSerializer
    pagination_class = None
    permission_classes = [IsAuthenticated, HasSchoolPermission]
    required_permissions = {"*": VIEW}
    student_access = frozenset({"list", "retrieve"})

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return ClassSubject.objects.none()
        return visible_courses(self.request)

    @extend_schema(parameters=[YEAR], responses=CourseSerializer(many=True))
    def list(self, request, *args, **kwargs):
        courses = self.get_queryset()
        if not request.is_student:
            courses = courses.filter(class_group__academic_year=_year(request))
        return Response(CourseSerializer(selectors.course_cards(request, courses), many=True).data)

    @extend_schema(responses=CourseDetailSerializer)
    def retrieve(self, request, pk=None):
        course = self.get_object()
        card = selectors.course_cards(request, ClassSubject.objects.filter(pk=course.pk))[0]
        card["assessments"] = selectors.course_assessments(request, course)
        return Response(CourseDetailSerializer(card).data)


@extend_schema_view(
    list=extend_schema(
        parameters=[
            OpenApiParameter("course", OpenApiTypes.INT),
            OpenApiParameter("due_from", OpenApiTypes.DATETIME),
            OpenApiParameter("due_to", OpenApiTypes.DATETIME),
            YEAR,
        ]
    )
)
class HomeworkViewSet(TenantModelViewSet):
    """Homework of the courses one sees, soonest first. Whoever runs the course sets it; students do it."""

    queryset = Homework.objects.select_related(
        "school", "class_subject__subject", "class_subject__class_group", "class_subject__teacher"
    )
    serializer_class = HomeworkSerializer
    audit_module = "learning"
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    required_permissions = {
        "list": VIEW,
        "retrieve": VIEW,
        "file": VIEW,
        "create": MANAGE,
        "partial_update": MANAGE,
        "destroy": MANAGE,
        "submissions": MANAGE,
        "submit": VIEW,
        "withdraw": VIEW,
    }
    student_access = frozenset({"list", "retrieve", "file", "submit", "withdraw"})

    def get_queryset(self):
        queryset = super().get_queryset()
        if getattr(self, "swagger_fake_view", False):
            return queryset
        courses = visible_courses(self.request)
        if self.action == "list":
            params = self.request.query_params
            if not self.request.is_student:
                courses = courses.filter(class_group__academic_year=_year(self.request))
            if params.get("course", "").isdigit():
                courses = courses.filter(pk=int(params["course"]))
            for name, lookup in (("due_from", "due_at__gte"), ("due_to", "due_at__lte")):
                moment = _moment(params.get(name, ""))
                if moment is not None:
                    queryset = queryset.filter(**{lookup: moment})
        return queryset.filter(class_subject__in=courses.values("pk"))

    def list(self, request, *args, **kwargs):
        page = self.paginate_queryset(self.filter_queryset(self.get_queryset()))
        rows = selectors.with_progress(request, page)
        return self.get_paginated_response(self.get_serializer(rows, many=True).data)

    def _one(self, homework, status_code=status.HTTP_200_OK):
        homework = selectors.with_progress(self.request, [homework])[0]
        return Response(self.get_serializer(homework).data, status=status_code)

    def retrieve(self, request, *args, **kwargs):
        return self._one(self.get_object())

    def _managed(self) -> Homework:
        homework = self.get_object()
        if not can_run_course(self.request, homework.class_subject):
            raise PermissionDenied()
        return homework

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            self.perform_create(serializer)
            services.announce_homework(serializer.instance)
        return self._one(serializer.instance, status.HTTP_201_CREATED)

    def perform_create(self, serializer):
        data = serializer.validated_data
        file = data.pop("file", None)
        data.pop("remove_file", None)
        if file is not None:
            data.update(attachment=file, attachment_name=file.name[:200])
        super().perform_create(serializer)

    def partial_update(self, request, *args, **kwargs):
        serializer = self.get_serializer(self._managed(), data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            self.perform_update(serializer)
        return self._one(serializer.instance)

    def perform_update(self, serializer):
        file = serializer.validated_data.pop("file", None)
        remove = serializer.validated_data.pop("remove_file", False)
        if file is not None or remove:
            services.set_attachment(serializer.instance, file)
        super().perform_update(serializer)

    def destroy(self, request, *args, **kwargs):
        services.delete_homework(self._managed(), request=request)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(responses={(200, "application/octet-stream"): bytes})
    @action(detail=True, methods=["get"])
    def file(self, request, pk=None):
        return attachment_response(self.get_object())

    def _student(self):
        enrollment = current_enrollment(self.request)
        if enrollment is None:  # staff: they set homework, they do not hand it in
            raise PermissionDenied()
        return enrollment.student

    @extend_schema(request={"multipart/form-data": SubmitSerializer}, responses=HomeworkSerializer)
    @action(detail=True, methods=["post"])
    def submit(self, request, pk=None):
        """Hand in one's work, or tick it as done when it is handed in class."""
        student, homework = self._student(), self.get_object()
        serializer = SubmitSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        services.submit(homework, student, text=data["text"], file=data.get("file"))
        return self._one(homework)

    @extend_schema(request=None, responses=HomeworkSerializer)
    @submit.mapping.delete
    def withdraw(self, request, pk=None):
        student, homework = self._student(), self.get_object()
        services.withdraw(homework, student)
        return self._one(homework)

    @extend_schema(responses=SubmissionRowSerializer(many=True))
    @action(detail=True, methods=["get"], pagination_class=None)
    def submissions(self, request, pk=None):
        """Every student of the class with what they handed in (and whoever left but had)."""
        homework = self._managed()
        done = {s.student_id: s for s in homework.submissions.select_related("student")}
        enrolled = Enrollment.objects.filter(
            class_group=homework.class_subject.class_group_id, status=Enrollment.Status.ACTIVE
        ).select_related("student")
        students = {pk: s.student for pk, s in done.items()} | {e.student_id: e.student for e in enrolled}
        for submission in done.values():
            submission.homework = homework
        rows = [
            {"student": s.pk, "student_name": s.full_name, "submission": done.get(s.pk)}
            for s in sorted(students.values(), key=lambda s: (s.last_name, s.first_name, s.pk))
        ]
        return Response(SubmissionRowSerializer(rows, many=True).data)


class SubmissionViewSet(viewsets.GenericViewSet):
    """One student's work: its file (for them and for whoever runs the course) and the teacher's comment."""

    queryset = Submission.objects.select_related(
        "homework__class_subject__subject", "homework__class_subject__class_group", "student__user", "school"
    )
    serializer_class = MySubmissionSerializer
    permission_classes = [IsAuthenticated, HasSchoolPermission]
    required_permissions = {"file": VIEW, "review": MANAGE}
    student_access = frozenset({"file"})

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Submission.objects.none()
        queryset = super().get_queryset().filter(school=self.request.school)
        if self.request.is_student:
            return queryset.filter(student__user=self.request.user)
        return queryset.filter(homework__class_subject__in=visible_courses(self.request).values("pk"))

    def _submission(self):
        submission = self.get_object()
        course = submission.homework.class_subject
        if not self.request.is_student and not can_run_course(self.request, course):
            raise PermissionDenied()
        return submission

    @extend_schema(responses={(200, "application/octet-stream"): bytes})
    @action(detail=True, methods=["get"])
    def file(self, request, pk=None):
        return attachment_response(self._submission())

    @extend_schema(request=FeedbackSerializer, responses=MySubmissionSerializer)
    @action(detail=True, methods=["post"])
    def review(self, request, pk=None):
        submission = self._submission()
        serializer = FeedbackSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.review(submission, serializer.validated_data["feedback"], actor=request.user)
        return Response(MySubmissionSerializer(submission).data)


@extend_schema_view(
    list=extend_schema(
        parameters=[
            OpenApiParameter("course", OpenApiTypes.INT),
            OpenApiParameter("scope", OpenApiTypes.STR, enum=["school", "courses"]),
            OpenApiParameter("show", OpenApiTypes.STR, enum=["unanswered", "mine"]),
        ]
    )
)
class TopicViewSet(TenantModelViewSet):
    """The forum: questions in a course, or open to the whole school. Everyone who sees a topic may reply."""

    queryset = Topic.objects.select_related(
        "school",
        "created_by",
        "class_subject__subject",
        "class_subject__class_group",
        "class_subject__teacher__user",
    )
    serializer_class = TopicSerializer
    audit_module = "learning"
    search_fields = ["title", "body"]
    required_permissions = {"*": VIEW}
    student_access = frozenset({"*"})  # what each person may change is checked below
    throttle_scope = "posting"

    def get_throttles(self):
        return [ScopedRateThrottle()] if self.action in {"create", "reply"} else []

    def get_queryset(self):
        queryset = super().get_queryset()
        if getattr(self, "swagger_fake_view", False):
            return queryset
        queryset = visible_topics(self.request, queryset).annotate(
            replies_count=Count("replies", distinct=True),
            answered=Exists(Reply.objects.filter(topic=OuterRef("pk"), is_answer=True)),
        )
        if self.action != "list":
            return queryset
        queryset = queryset.order_by(*Topic._meta.ordering)
        params = self.request.query_params
        if params.get("course", "").isdigit():
            queryset = queryset.filter(class_subject=int(params["course"]))
        if params.get("scope") in {"school", "courses"}:
            queryset = queryset.filter(class_subject__isnull=params["scope"] == "school")
        if params.get("show") == "unanswered":
            queryset = queryset.filter(answered=False, closed=False)
        elif params.get("show") == "mine":
            queryset = queryset.filter(created_by=self.request.user)
        return queryset

    def list(self, request, *args, **kwargs):
        page = self.paginate_queryset(self.filter_queryset(self.get_queryset()))
        people = describe(request.school, [t.created_by_id for t in page])
        context = {**self.get_serializer_context(), "people": people}
        return self.get_paginated_response(TopicSerializer(page, many=True, context=context).data)

    def _one(self, pk, status_code=status.HTTP_200_OK):
        topic = get_object_or_404(self.get_queryset().prefetch_related("replies"), pk=pk)
        people = describe(
            self.request.school, [topic.created_by_id, *(r.author_id for r in topic.replies.all())]
        )
        context = {**self.get_serializer_context(), "people": people}
        return Response(TopicDetailSerializer(topic, context=context).data, status=status_code)

    @extend_schema(responses=TopicDetailSerializer)
    def retrieve(self, request, *args, **kwargs):
        return self._one(self.get_object().pk)

    @extend_schema(responses={201: TopicDetailSerializer})
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        course = data.get("class_subject")
        if course is not None and not visible_courses(request).filter(pk=course.pk).exists():
            raise PermissionDenied()
        if not can_moderate(request, Topic(class_subject=course)):
            data.pop("pinned", None)
            data.pop("closed", None)
        topic = serializer.save(school=request.school, created_by=request.user)
        services.announce_topic(topic)
        return self._one(topic.pk, status.HTTP_201_CREATED)

    @extend_schema(responses=TopicDetailSerializer)
    def partial_update(self, request, *args, **kwargs):
        """The author corrects their words; a moderator pins or closes. A topic never moves."""
        topic = self.get_object()
        serializer = self.get_serializer(topic, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        data.pop("class_subject", None)
        if {"title", "body"} & set(data) and topic.created_by_id != request.user.pk:
            raise PermissionDenied()
        if {"pinned", "closed"} & set(data) and not can_moderate(request, topic):
            raise PermissionDenied()
        self.perform_update(serializer)
        return self._one(topic.pk)

    def destroy(self, request, *args, **kwargs):
        """A moderator, or the author as long as nobody has replied."""
        topic = self.get_object()
        own = topic.created_by_id == request.user.pk and topic.replies_count == 0
        if not own and not can_moderate(request, topic):
            raise PermissionDenied()
        self.perform_destroy(topic)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(request=ReplyInputSerializer, responses={201: TopicDetailSerializer})
    @action(detail=True, methods=["post"])
    def reply(self, request, pk=None):
        topic = self.get_object()
        serializer = ReplyInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.reply(topic, request.user, serializer.validated_data["body"])
        return self._one(topic.pk, status.HTTP_201_CREATED)

    @extend_schema(request=None, responses=TopicDetailSerializer)
    @action(detail=True, methods=["post"], url_path=r"answer/(?P<link_id>\d+)")
    def answer(self, request, pk=None, link_id=None):
        """Mark the reply that answers the question: whoever asked decides, or the teacher."""
        topic = self.get_object()
        if topic.created_by_id != request.user.pk and not can_moderate(request, topic):
            raise PermissionDenied()
        services.mark_answer(topic, int(link_id))
        return self._one(topic.pk)

    @extend_schema(request=None, responses=TopicDetailSerializer)
    @action(detail=True, methods=["delete"], url_path=r"replies/(?P<link_id>\d+)")
    def delete_reply(self, request, pk=None, link_id=None):
        topic = self.get_object()
        reply = get_object_or_404(Reply, pk=link_id, topic=topic)
        if reply.author_id != request.user.pk and not can_moderate(request, topic):
            raise PermissionDenied()
        services.delete_reply(reply, request=request)
        return self._one(topic.pk)


class AgendaView(APIView):
    """The signed-in person's calendar: school events, homework, tests and exams."""

    permission_classes = [IsAuthenticated, HasSchoolPermission]
    required_permissions = {"get": VIEW}
    student_access = frozenset({"get"})

    @extend_schema(
        parameters=[
            OpenApiParameter("date_from", OpenApiTypes.DATE, required=True),
            OpenApiParameter("date_to", OpenApiTypes.DATE, required=True),
        ],
        responses=AgendaItemSerializer(many=True),
    )
    def get(self, request):
        dates = AgendaRangeSerializer(data=request.query_params)
        dates.is_valid(raise_exception=True)
        items = selectors.agenda(request, **dates.validated_data)
        return Response(AgendaItemSerializer(items, many=True).data)


class MyResultsView(APIView):
    """The signed-in student's published results: averages term by term, and their mark in each course."""

    permission_classes = [IsAuthenticated, HasSchoolPermission]
    required_permissions = {"get": VIEW}
    student_access = frozenset({"get"})

    @extend_schema(responses=MyResultsSerializer)
    def get(self, request):
        enrollment = current_enrollment(request)
        if enrollment is None:
            return Response(MyResultsSerializer({"results": None, "courses": []}).data)
        marks = selectors.course_marks(enrollment)
        courses = visible_courses(request).select_related("subject", "teacher").order_by("subject__name")
        rows = [
            {
                "id": c.pk,
                "subject_name": c.subject.name,
                "teacher_name": c.teacher.full_name if c.teacher else "",
                "coefficient": c.coefficient,
                "marks": marks.get(c.pk, []),
            }
            for c in courses
        ]
        return Response(MyResultsSerializer({"results": student_results(enrollment), "courses": rows}).data)
