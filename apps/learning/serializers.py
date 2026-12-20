from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.academics.models import ClassSubject
from apps.assessments.serializers import StudentResultsSerializer
from apps.core.files import COURSEWORK_TYPES, MAX_DOCUMENT_BYTES, validate_upload
from apps.core.serializers import TenantPrimaryKeyRelatedField
from apps.people.directory import person

from .models import HOMEWORK_STATUSES, Homework, Submission, Topic
from .scoping import can_moderate, can_run_course


def check_coursework_file(file):
    if file is not None:
        validate_upload(file, allowed_types=COURSEWORK_TYPES, max_bytes=MAX_DOCUMENT_BYTES)
    return file


def mark_field(**kwargs):
    return serializers.DecimalField(
        max_digits=8, decimal_places=3, allow_null=True, normalize_output=True, **kwargs
    )


class PersonSerializer(serializers.Serializer):
    id = serializers.IntegerField(allow_null=True)
    name = serializers.CharField()
    role = serializers.ChoiceField(choices=["student", "teacher", "staff", "director", "platform", "former"])
    detail = serializers.CharField()


# --- courses ----------------------------------------------------------------------------------


class TermMarkSerializer(serializers.Serializer):
    term = serializers.IntegerField()
    term_name = serializers.CharField()
    mark = mark_field()
    rank = serializers.IntegerField(allow_null=True)


class NextHomeworkSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    title = serializers.CharField()
    due_at = serializers.DateTimeField()


class NextExamSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    date = serializers.DateField()


class CourseSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    subject_name = serializers.CharField()
    subject_code = serializers.CharField()
    class_group = serializers.IntegerField()
    class_name = serializers.CharField()
    level_name = serializers.CharField()
    coefficient = serializers.DecimalField(max_digits=4, decimal_places=1)
    weekly_hours = serializers.DecimalField(max_digits=4, decimal_places=1, allow_null=True)
    teacher_name = serializers.CharField()
    teacher_user = serializers.IntegerField(allow_null=True, help_text="To write to them; null = no account.")
    students = serializers.IntegerField()
    homework_this_week = serializers.IntegerField()
    next_homework = NextHomeworkSerializer(allow_null=True)
    next_exam = NextExamSerializer(allow_null=True)
    unanswered = serializers.IntegerField(help_text="Open forum questions nobody has replied to.")
    mark = mark_field()
    mark_term = serializers.CharField()
    mark_out_of = mark_field()
    marks = TermMarkSerializer(many=True)
    can_manage = serializers.BooleanField()


class CourseAssessmentSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    category = serializers.CharField()
    date = serializers.DateField(allow_null=True)
    max_score = serializers.DecimalField(max_digits=8, decimal_places=2, normalize_output=True)
    term = serializers.IntegerField()
    term_name = serializers.CharField()
    published = serializers.BooleanField()
    gradebook = serializers.IntegerField(allow_null=True)
    score = serializers.DecimalField(max_digits=8, decimal_places=2, allow_null=True, normalize_output=True)
    excused = serializers.BooleanField()
    comment = serializers.CharField()


class CourseDetailSerializer(CourseSerializer):
    assessments = CourseAssessmentSerializer(many=True)


class CourseMarksSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    subject_name = serializers.CharField()
    teacher_name = serializers.CharField()
    coefficient = serializers.DecimalField(max_digits=4, decimal_places=1)
    marks = TermMarkSerializer(many=True)


class MyResultsSerializer(serializers.Serializer):
    results = StudentResultsSerializer(allow_null=True)
    courses = CourseMarksSerializer(many=True)


# --- homework ---------------------------------------------------------------------------------


class MySubmissionSerializer(serializers.ModelSerializer):
    late = serializers.SerializerMethodField()

    class Meta:
        model = Submission
        fields = ["id", "text", "attachment_name", "submitted_at", "late", "feedback", "reviewed_at"]

    def get_late(self, obj) -> bool:
        return obj.submitted_at > obj.homework.due_at


class HomeworkSerializer(serializers.ModelSerializer):
    class_subject = TenantPrimaryKeyRelatedField(
        queryset=ClassSubject.objects.select_related("class_group", "subject", "teacher")
    )
    subject_name = serializers.CharField(source="class_subject.subject.name", read_only=True)
    class_name = serializers.CharField(source="class_subject.class_group.name", read_only=True)
    teacher_name = serializers.SerializerMethodField()
    file = serializers.FileField(write_only=True, required=False, allow_null=True)
    remove_file = serializers.BooleanField(write_only=True, required=False, default=False)
    can_manage = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()
    submission = serializers.SerializerMethodField()
    handed_in = serializers.SerializerMethodField()
    reviewed = serializers.SerializerMethodField()
    expected = serializers.SerializerMethodField()

    class Meta:
        model = Homework
        fields = [
            "id",
            "class_subject",
            "subject_name",
            "class_name",
            "teacher_name",
            "title",
            "instructions",
            "due_at",
            "online",
            "attachment_name",
            "file",
            "remove_file",
            "can_manage",
            "status",
            "submission",
            "handed_in",
            "reviewed",
            "expected",
            "created_at",
        ]
        read_only_fields = ["attachment_name", "created_at"]

    def get_teacher_name(self, obj) -> str:
        teacher = obj.class_subject.teacher
        return teacher.full_name if teacher else ""

    def get_can_manage(self, obj) -> bool:
        return can_run_course(self.context["request"], obj.class_subject)

    @extend_schema_field(
        serializers.ChoiceField(
            choices=HOMEWORK_STATUSES, allow_null=True, help_text="For the signed-in student."
        )
    )
    def get_status(self, obj) -> str | None:
        if not self.context["request"].is_student:
            return None
        if getattr(obj, "mine", None) is not None:
            return "done"
        return "late" if obj.due_at < timezone.now() else "todo"

    @extend_schema_field(MySubmissionSerializer(allow_null=True))
    def get_submission(self, obj) -> dict | None:
        mine = getattr(obj, "mine", None)
        if mine is None:
            return None
        mine.homework = obj
        return dict(MySubmissionSerializer(mine).data)

    @extend_schema_field(serializers.IntegerField(allow_null=True))
    def get_handed_in(self, obj) -> int | None:
        return getattr(obj, "handed_in", None)

    @extend_schema_field(serializers.IntegerField(allow_null=True))
    def get_reviewed(self, obj) -> int | None:
        return getattr(obj, "reviewed", None)

    @extend_schema_field(serializers.IntegerField(allow_null=True))
    def get_expected(self, obj) -> int | None:
        return getattr(obj, "expected", None)

    def validate_file(self, file):
        return check_coursework_file(file)

    def validate_class_subject(self, course):
        if self.instance is not None and course.pk != self.instance.class_subject_id:
            raise serializers.ValidationError(_("Homework stays in the course it was set in."))
        if not can_run_course(self.context["request"], course):
            raise serializers.ValidationError(_("You can only set homework in the subjects you teach."))
        return course

    def validate_due_at(self, value):
        if value < timezone.now() and (self.instance is None or value != self.instance.due_at):
            raise serializers.ValidationError(_("Choose a date in the future."))
        return value


class SubmitSerializer(serializers.Serializer):
    text = serializers.CharField(max_length=10000, required=False, allow_blank=True, default="")
    file = serializers.FileField(required=False, allow_null=True)

    def validate_file(self, file):
        return check_coursework_file(file)


class SubmissionRowSerializer(serializers.Serializer):
    """One student of the class, whether or not they handed something in."""

    student = serializers.IntegerField()
    student_name = serializers.CharField()
    submission = MySubmissionSerializer(allow_null=True)


class FeedbackSerializer(serializers.Serializer):
    feedback = serializers.CharField(max_length=2000, allow_blank=True)


# --- forum ------------------------------------------------------------------------------------


class ReplySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    author = PersonSerializer()
    body = serializers.CharField()
    is_answer = serializers.BooleanField()
    created_at = serializers.DateTimeField()
    can_delete = serializers.BooleanField()


class ReplyInputSerializer(serializers.Serializer):
    body = serializers.CharField(max_length=5000)


class TopicSerializer(serializers.ModelSerializer):
    class_subject = TenantPrimaryKeyRelatedField(
        queryset=ClassSubject.objects.select_related("class_group", "subject", "teacher"),
        allow_null=True,
        required=False,
    )
    subject_name = serializers.SerializerMethodField()
    class_name = serializers.SerializerMethodField()
    author = serializers.SerializerMethodField()
    replies_count = serializers.SerializerMethodField()
    answered = serializers.SerializerMethodField()
    can_moderate = serializers.SerializerMethodField()
    is_mine = serializers.SerializerMethodField()

    class Meta:
        model = Topic
        fields = [
            "id",
            "class_subject",
            "subject_name",
            "class_name",
            "title",
            "body",
            "author",
            "pinned",
            "closed",
            "replies_count",
            "answered",
            "can_moderate",
            "is_mine",
            "last_activity_at",
            "created_at",
        ]
        read_only_fields = ["last_activity_at", "created_at"]

    def get_subject_name(self, obj) -> str:
        return obj.class_subject.subject.name if obj.class_subject else ""

    def get_class_name(self, obj) -> str:
        return obj.class_subject.class_group.name if obj.class_subject else ""

    @extend_schema_field(PersonSerializer)
    def get_author(self, obj) -> dict:
        return person(self.context.get("people", {}), obj.created_by_id)

    def get_replies_count(self, obj) -> int:
        return getattr(obj, "replies_count", 0)

    def get_answered(self, obj) -> bool:
        return bool(getattr(obj, "answered", False))

    def get_can_moderate(self, obj) -> bool:
        return can_moderate(self.context["request"], obj)

    def get_is_mine(self, obj) -> bool:
        return obj.created_by_id == self.context["request"].user.pk


class TopicDetailSerializer(TopicSerializer):
    replies = serializers.SerializerMethodField()

    class Meta(TopicSerializer.Meta):
        fields = [*TopicSerializer.Meta.fields, "replies"]

    @extend_schema_field(ReplySerializer(many=True))
    def get_replies(self, obj) -> list[dict]:
        people = self.context.get("people", {})
        me = self.context["request"].user.pk
        moderator = can_moderate(self.context["request"], obj)
        rows = [
            {
                "id": r.pk,
                "author": person(people, r.author_id),
                "body": r.body,
                "is_answer": r.is_answer,
                "created_at": r.created_at,
                "can_delete": moderator or r.author_id == me,
            }
            for r in obj.replies.all()
        ]
        return list(ReplySerializer(rows, many=True).data)


# --- calendar ---------------------------------------------------------------------------------


class AgendaRangeSerializer(serializers.Serializer):
    date_from = serializers.DateField()
    date_to = serializers.DateField()

    def validate(self, attrs):
        if attrs["date_to"] < attrs["date_from"] or (attrs["date_to"] - attrs["date_from"]).days > 100:
            raise serializers.ValidationError(_("Ask for at most 100 days."))
        return attrs


class AgendaItemSerializer(serializers.Serializer):
    type = serializers.ChoiceField(choices=["event", "homework", "assessment"])
    id = serializers.IntegerField()
    kind = serializers.CharField()
    title = serializers.CharField()
    date = serializers.DateField()
    end_date = serializers.DateField()
    time = serializers.TimeField(allow_null=True)
    done = serializers.BooleanField()
    course = serializers.IntegerField(allow_null=True)
    subject_name = serializers.CharField()
    class_name = serializers.CharField()
