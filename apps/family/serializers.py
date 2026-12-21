from rest_framework import serializers

from apps.attendance.models import Status
from apps.attendance.serializers import TotalsSerializer
from apps.learning.models import HOMEWORK_STATUSES
from apps.learning.serializers import mark_field
from apps.people.models import StudentGuardian
from apps.people.serializers import file_url


class StudentCardSerializer(serializers.Serializer):
    full_name = serializers.CharField()
    student_number = serializers.CharField()
    class_name = serializers.CharField()
    academic_year_name = serializers.CharField()
    date_of_birth = serializers.DateField(allow_null=True)
    photo_url = serializers.SerializerMethodField()

    def get_photo_url(self, obj) -> str | None:
        return file_url(obj["photo"], self.context.get("request"))


class LatestAverageSerializer(serializers.Serializer):
    term_name = serializers.CharField()
    average = mark_field()
    out_of = mark_field()
    mention = serializers.CharField()


class ChildSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    full_name = serializers.CharField()
    first_name = serializers.CharField()
    relationship = serializers.ChoiceField(choices=StudentGuardian.Relationship.choices)
    level_name = serializers.CharField()
    absent = serializers.IntegerField()
    late = serializers.IntegerField()
    excused = serializers.IntegerField()
    homework_due = serializers.IntegerField(help_text="Due within a week and not done yet.")
    homework_late = serializers.IntegerField(help_text="Not done, and due in the last two weeks.")
    latest = LatestAverageSerializer(allow_null=True)
    card = StudentCardSerializer()


class ChildEventSerializer(serializers.Serializer):
    """No `note`: those are written by the staff for the staff."""

    date = serializers.DateField()
    class_name = serializers.CharField()
    status = serializers.ChoiceField(choices=Status.choices)
    minutes_late = serializers.IntegerField(allow_null=True)


class ChildAttendanceSerializer(TotalsSerializer):
    days = serializers.IntegerField()
    events = ChildEventSerializer(many=True)


class ChildHomeworkSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    subject_name = serializers.CharField()
    teacher_name = serializers.CharField()
    title = serializers.CharField()
    instructions = serializers.CharField()
    due_at = serializers.DateTimeField()
    status = serializers.ChoiceField(
        choices=HOMEWORK_STATUSES, allow_null=True, help_text="Null: the student has no sign-in."
    )
