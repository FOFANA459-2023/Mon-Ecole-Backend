from collections import defaultdict
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from django.db.models import Count, Q
from django.utils import timezone

from apps.academics.models import ClassSubject
from apps.administration.models import CalendarEvent
from apps.assessments.models import Assessment, Grade, Gradebook
from apps.assessments.reportcards import student_results
from apps.assessments.selectors import class_results
from apps.assessments.services import scale_for
from apps.enrollments.models import Enrollment

from .models import Homework, Submission, Topic
from .scoping import can_run_course, current_enrollment, visible_courses

REMINDER_DAYS = 7


def course_marks(enrollment: Enrollment) -> dict[int, list[dict[str, Any]]]:
    """The student's mark in each course, term by term: published marks only."""
    class_group = enrollment.class_group
    terms = (
        class_group.academic_year.terms.filter(
            gradebooks__class_subject__class_group=class_group,
            gradebooks__status=Gradebook.Status.PUBLISHED,
        )
        .distinct()
        .order_by("order")
    )
    marks: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for term in terms:
        results = class_results(class_group, term, published_only=True)
        row = next((s for s in results["students"] if s["enrollment"] == enrollment.pk), None)
        for mark in row["marks"] if row else []:
            marks[mark["class_subject"]].append(
                {"term": term.pk, "term_name": term.name, "mark": mark["mark"], "rank": mark["rank"]}
            )
    return marks


def enrollment_results(enrollment: Enrollment | None) -> dict[str, Any]:
    """A student's published results this year: averages term by term, and their mark in each course."""
    if enrollment is None:
        return {"results": None, "courses": []}
    marks = course_marks(enrollment)
    courses = (
        ClassSubject.objects.filter(class_group=enrollment.class_group_id)
        .select_related("subject", "teacher")
        .order_by("subject__name")
    )
    return {
        "results": student_results(enrollment),
        "courses": [
            {
                "id": c.pk,
                "subject_name": c.subject.name,
                "teacher_name": c.teacher.full_name if c.teacher else "",
                "coefficient": c.coefficient,
                "marks": marks.get(c.pk, []),
            }
            for c in courses
        ],
    }


def course_cards(request, courses) -> list[dict[str, Any]]:
    """What each course card shows: the teacher, the mark, what is due and what is coming."""
    courses = list(
        courses.select_related("subject", "teacher", "class_group__level").order_by(
            "class_group__level__order", "class_group__name", "subject__name"
        )
    )
    ids = [c.pk for c in courses]
    now, today = timezone.now(), timezone.localdate()
    enrollment = current_enrollment(request)

    upcoming = Homework.objects.filter(class_subject__in=ids, due_at__gte=now).order_by("due_at", "id")
    if enrollment is not None:
        upcoming = upcoming.exclude(submissions__student=enrollment.student_id)
    due: dict[int, list[Homework]] = defaultdict(list)
    for homework in upcoming:
        due[homework.class_subject_id].append(homework)
    exams: dict[int, Assessment] = {}
    for exam in (
        Assessment.objects.filter(gradebook__class_subject__in=ids, date__gte=today)
        .select_related("gradebook")
        .order_by("date", "id")
    ):
        exams.setdefault(exam.gradebook.class_subject_id, exam)
    students = dict(
        Enrollment.objects.filter(
            class_group__in={c.class_group_id for c in courses}, status=Enrollment.Status.ACTIVE
        )
        .values_list("class_group")
        .annotate(n=Count("id"))
    )
    waiting = dict(
        Topic.objects.filter(class_subject__in=ids, closed=False, replies__isnull=True)
        .values_list("class_subject")
        .annotate(n=Count("id"))
    )
    marks = course_marks(enrollment) if enrollment else {}
    scale = scale_for(request.school, enrollment.class_group.level) if enrollment else None
    soon = now + timedelta(days=REMINDER_DAYS)
    cards = []
    for c in courses:
        latest = next((m for m in reversed(marks.get(c.pk, [])) if m["mark"] is not None), None)
        cards.append(
            {
                "id": c.pk,
                "subject_name": c.subject.name,
                "subject_code": c.subject.code,
                "class_group": c.class_group_id,
                "class_name": c.class_group.name,
                "level_name": c.class_group.level.name,
                "coefficient": c.coefficient,
                "weekly_hours": c.weekly_hours,
                "teacher_name": c.teacher.full_name if c.teacher else "",
                "teacher_user": c.teacher.user_id if c.teacher else None,
                "students": students.get(c.class_group_id, 0),
                "homework_this_week": sum(1 for h in due[c.pk] if h.due_at <= soon),
                "next_homework": due[c.pk][0] if due[c.pk] else None,
                "next_exam": exams.get(c.pk),
                "unanswered": waiting.get(c.pk, 0),
                "mark": latest["mark"] if latest else None,
                "mark_term": latest["term_name"] if latest else "",
                "mark_out_of": scale.max_mark if scale else None,
                "marks": marks.get(c.pk, []),
                "can_manage": can_run_course(request, c),
            }
        )
    return cards


def course_assessments(request, course: ClassSubject) -> list[dict[str, Any]]:
    """The tests and exams of a course. A student sees their own score once the marks are published."""
    enrollment = current_enrollment(request)
    scores = (
        {
            g.assessment_id: g
            for g in Grade.objects.filter(
                enrollment=enrollment,
                assessment__gradebook__class_subject=course,
                assessment__gradebook__status=Gradebook.Status.PUBLISHED,
            )
        }
        if enrollment
        else {}
    )
    rows = []
    for a in (
        Assessment.objects.filter(gradebook__class_subject=course)
        .select_related("gradebook__term", "category")
        .order_by("gradebook__term__order", "date", "id")
    ):
        grade = scores.get(a.pk)
        rows.append(
            {
                "id": a.pk,
                "name": a.name,
                "category": a.category.name,
                "date": a.date,
                "max_score": a.max_score,
                "term": a.gradebook.term_id,
                "term_name": a.gradebook.term.name,
                "published": a.gradebook.status == Gradebook.Status.PUBLISHED,
                "gradebook": None if enrollment else a.gradebook_id,
                "score": grade.score if grade else None,
                "excused": grade.excused if grade else False,
                "comment": grade.comment if grade else "",
            }
        )
    return rows


def with_progress(request, homework: list[Homework]) -> list[Homework]:
    """Attach the student's own work (`mine`), or how many handed it in (`handed_in` / `expected`)."""
    enrollment = current_enrollment(request)
    ids = [h.pk for h in homework]
    if request.is_student:
        mine = {
            s.homework_id: s
            for s in Submission.objects.filter(
                homework__in=ids, student=enrollment.student_id if enrollment else None
            )
        }
        for h in homework:
            h.mine = mine.get(h.pk)  # type: ignore[attr-defined]
        return homework
    counts = {
        row["homework"]: row
        for row in Submission.objects.filter(homework__in=ids)
        .values("homework")
        .annotate(n=Count("id"), reviewed=Count("id", filter=Q(reviewed_at__isnull=False)))
    }
    expected = dict(
        Enrollment.objects.filter(
            class_group__in={h.class_subject.class_group_id for h in homework},
            status=Enrollment.Status.ACTIVE,
        )
        .values_list("class_group")
        .annotate(n=Count("id"))
    )
    for h in homework:
        row = counts.get(h.pk)
        h.handed_in = row["n"] if row else 0  # type: ignore[attr-defined]
        h.reviewed = row["reviewed"] if row else 0  # type: ignore[attr-defined]
        h.expected = expected.get(h.class_subject.class_group_id, 0)  # type: ignore[attr-defined]
    return homework


def _course_label(course: ClassSubject) -> dict[str, Any]:
    return {
        "course": course.pk,
        "subject_name": course.subject.name,
        "class_name": course.class_group.name,
    }


def agenda(request, date_from: date, date_to: date) -> list[dict[str, Any]]:
    """The calendar of the signed-in person: the school's events that concern them, the homework of their
    courses and the dated tests and exams. Students do not see staff meetings."""
    courses = visible_courses(request)
    none = {"course": None, "subject_name": "", "class_name": ""}
    items: list[dict[str, Any]] = []

    events = CalendarEvent.objects.filter(
        school=request.school, start_date__lte=date_to, end_date__gte=date_from
    )
    if request.is_student:
        enrollment = current_enrollment(request)
        level = enrollment.class_group.level_id if enrollment else None
        events = (
            events.exclude(kind=CalendarEvent.Kind.MEETING)
            .filter(Q(levels__isnull=True) | Q(levels=level))
            .distinct()
        )
    for event in events[:300]:
        items.append(
            {
                "type": "event",
                "id": event.pk,
                "kind": event.kind,
                "title": event.title,
                "date": event.start_date,
                "end_date": event.end_date,
                "time": event.start_time,
                "done": False,
                **none,
            }
        )

    # Whoever sees the whole school keeps a readable calendar: school events only, not every class's work.
    own = courses if request.is_student else courses.filter(teacher__user=request.user)
    own = own.select_related("subject", "class_group")
    labels = {c.pk: _course_label(c) for c in own}
    zone = ZoneInfo(request.school.timezone)
    homework = list(
        Homework.objects.filter(
            class_subject__in=labels,
            due_at__gte=datetime.combine(date_from, time.min, zone),
            due_at__lte=datetime.combine(date_to, time.max, zone),
        ).select_related("class_subject")[:300]
    )
    for h in with_progress(request, homework):
        local = timezone.localtime(h.due_at, zone)
        items.append(
            {
                "type": "homework",
                "id": h.pk,
                "kind": "homework",
                "title": h.title,
                "date": local.date(),
                "end_date": local.date(),
                "time": local.time(),
                "done": getattr(h, "mine", None) is not None,
                **labels[h.class_subject_id],
            }
        )
    for a in Assessment.objects.filter(
        gradebook__class_subject__in=labels, date__gte=date_from, date__lte=date_to
    ).select_related("gradebook")[:300]:
        items.append(
            {
                "type": "assessment",
                "id": a.pk,
                "kind": "assessment",
                "title": a.name,
                "date": a.date,
                "end_date": a.date,
                "time": None,
                "done": False,
                **labels[a.gradebook.class_subject_id],
            }
        )
    return sorted(items, key=lambda i: (i["date"], i["time"] or time.min, i["type"], i["id"]))
