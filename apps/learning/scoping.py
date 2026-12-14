"""Who sees which course, homework and topic, and who runs them.

A student sees the courses of the class they are enrolled in this year. A teacher sees the subjects they teach
and those of the class they lead; someone who sees every class (the Director) sees every course. Only the
teacher of the subject, or someone who sees every class, sets homework and runs its forum.
"""

from django.db.models import Q

from apps.academics.models import ClassSubject
from apps.academics.scoping import sees_all_classes, staff_profile
from apps.academics.services import current_year
from apps.enrollments.models import Enrollment

MANAGE = "learning.manage"
_UNSET = object()


def current_enrollment(request) -> Enrollment | None:
    """The signed-in student's enrolment in the current school year."""
    if hasattr(request, "_enrollment"):
        return request._enrollment
    enrollment = None
    if request.is_student:
        enrollment = (
            Enrollment.objects.filter(
                school=request.school,
                student__user=request.user,
                student__school=request.school,
                status=Enrollment.Status.ACTIVE,
                academic_year=current_year(request.school),
            )
            .select_related("student", "class_group__level", "class_group__academic_year")
            .first()
        )
    request._enrollment = enrollment
    return enrollment


def _staff(request):
    cached = getattr(request, "_staff_profile", _UNSET)
    if cached is _UNSET:
        cached = request._staff_profile = staff_profile(request)
    return cached


def visible_courses(request):
    courses = ClassSubject.objects.filter(school=request.school)
    if request.is_student:
        enrollment = current_enrollment(request)
        return courses.filter(class_group=enrollment.class_group_id) if enrollment else courses.none()
    if sees_all_classes(request):
        return courses
    staff = _staff(request)
    if staff is None:
        return courses.none()
    return courses.filter(Q(teacher=staff) | Q(class_group__class_teacher=staff))


def can_run_course(request, course: ClassSubject) -> bool:
    if request.is_student or MANAGE not in request.permission_codes:
        return False
    if sees_all_classes(request):
        return True
    staff = _staff(request)
    return staff is not None and course.teacher_id == staff.pk


def visible_topics(request, queryset):
    return queryset.filter(
        Q(class_subject__isnull=True) | Q(class_subject__in=visible_courses(request).values("pk"))
    )


def can_moderate(request, topic) -> bool:
    """Pin, close, remove: whoever runs the course; for the school's forum, whoever runs every course."""
    if topic.class_subject_id is not None:
        return can_run_course(request, topic.class_subject)
    return not request.is_student and MANAGE in request.permission_codes and sees_all_classes(request)
