"""What a parent sees of their children. Nothing is stored here: the children are those whose record names the
signed-in person as a parent, worked out at every request, so unlinking a parent acts at once.

Left out on purpose: marks that are not published, the notes staff write on an absence, the teacher's
comments on homework and every other student.
"""

from datetime import timedelta
from typing import Any

from django.utils import timezone

from apps.academics.services import current_year
from apps.assessments import engine
from apps.assessments.selectors import class_results
from apps.assessments.services import scale_for
from apps.attendance.selectors import student_summary
from apps.enrollments.models import Enrollment
from apps.learning.models import Homework, Submission
from apps.people.models import Student, StudentGuardian

HOMEWORK_PAST = timedelta(days=14)
HOMEWORK_SOON = timedelta(days=7)


def my_children(request):
    if not getattr(request, "is_parent", False):
        return Student.objects.none()
    links = StudentGuardian.objects.filter(school=request.school, guardian__user=request.user)
    return Student.objects.filter(
        school=request.school, status=Student.Status.ACTIVE, pk__in=links.values("student")
    ).select_related("school", "user")


def enrollment_of(student: Student) -> Enrollment | None:
    """The child's class this school year."""
    return (
        student.enrollments.filter(
            status=Enrollment.Status.ACTIVE, academic_year=current_year(student.school)
        )
        .select_related("student", "academic_year", "class_group__level", "class_group__academic_year")
        .first()
    )


def card(student: Student, enrollment: Enrollment | None) -> dict[str, Any]:
    """The school ID card, as printed."""
    return {
        "full_name": student.full_name,
        "student_number": student.student_number,
        "class_name": enrollment.class_group.name if enrollment else "",
        "academic_year_name": enrollment.academic_year.name if enrollment else "",
        "date_of_birth": student.date_of_birth,
        "photo": student.photo,
    }


def latest_average(enrollment: Enrollment | None) -> dict[str, Any] | None:
    """The last term with published marks."""
    if enrollment is None:
        return None
    class_group = enrollment.class_group
    scale = scale_for(class_group.school, class_group.level)
    for term in class_group.academic_year.terms.order_by("-order"):
        results = class_results(class_group, term, published_only=True)
        row = next((s for s in results["students"] if s["enrollment"] == enrollment.pk), None)
        if row is not None and row["average"] is not None:
            return {
                "term_name": term.name,
                "average": row["average"],
                "out_of": scale.max_mark,
                "mention": engine.mention(row["average"], scale.mentions or []),
            }
    return None


def attendance(student: Student) -> dict[str, Any] | None:
    """This school year's totals and the days the child was not simply present, without the staff's notes."""
    year = current_year(student.school)
    return student_summary(student, year) if year is not None else None


def homework(student: Student, enrollment: Enrollment | None) -> list[dict[str, Any]]:
    """What is due, and what was due in the last two weeks."""
    if enrollment is None:
        return []
    now = timezone.now()
    rows = Homework.objects.filter(
        class_subject__class_group=enrollment.class_group_id, due_at__gte=now - HOMEWORK_PAST
    ).select_related("class_subject__subject", "class_subject__teacher")[:100]
    done = set(
        Submission.objects.filter(homework__in=rows, student=student).values_list("homework", flat=True)
    )

    def status(item: Homework) -> str | None:
        if item.pk in done:
            return "done"
        if student.user_id is None:
            return None  # no sign-in: whether it was done is not known here
        return "late" if item.due_at < now else "todo"

    return [
        {
            "id": h.pk,
            "subject_name": h.class_subject.subject.name,
            "teacher_name": h.class_subject.teacher.full_name if h.class_subject.teacher else "",
            "title": h.title,
            "instructions": h.instructions,
            "due_at": h.due_at,
            "status": status(h),
        }
        for h in rows
    ]


def child_cards(request) -> list[dict[str, Any]]:
    """One card per child: their class, their absences, their last average and what is due this week."""
    relationships = dict(
        StudentGuardian.objects.filter(school=request.school, guardian__user=request.user).values_list(
            "student", "relationship"
        )
    )
    now = timezone.now()
    soon = now + HOMEWORK_SOON
    rows = []
    for student in my_children(request).order_by("first_name", "last_name", "pk"):
        enrollment = enrollment_of(student)
        totals = attendance(student) or {}
        work = [h for h in homework(student, enrollment) if h["status"] != "done"]
        rows.append(
            {
                "id": student.pk,
                "full_name": student.full_name,
                "first_name": student.first_name,
                "relationship": relationships[student.pk],
                "level_name": enrollment.class_group.level.name if enrollment else "",
                "absent": totals.get("absent", 0),
                "late": totals.get("late", 0),
                "excused": totals.get("excused", 0),
                "homework_due": sum(1 for h in work if now <= h["due_at"] <= soon),
                "homework_late": sum(1 for h in work if h["status"] == "late"),
                "latest": latest_average(enrollment),
                "card": card(student, enrollment),
            }
        )
    return rows
