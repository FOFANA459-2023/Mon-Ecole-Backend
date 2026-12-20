"""Who someone is in a school, as other members see them: a name, what they are there, and a detail (a
student's class, a teacher's job). Nothing else — no email, phone or username."""

from collections.abc import Iterable
from typing import Any

from apps.accounts.models import Membership, User
from apps.accounts.permissions_registry import DIRECTOR, PARENT, STUDENT
from apps.enrollments.models import Enrollment

from .models import StaffMember, Student


def describe(school, user_ids: Iterable[int | None]) -> dict[int, dict[str, Any]]:
    ids = {pk for pk in user_ids if pk is not None}
    if not ids:
        return {}
    users = {u.pk: u for u in User.objects.filter(pk__in=ids)}
    people = {
        pk: {
            "id": pk,
            "name": user.full_name if user.has_real_email or user.get_full_name() else user.username,
        }
        | {"role": "platform" if user.is_superuser else "staff", "detail": ""}
        for pk, user in users.items()
    }
    memberships = Membership.objects.filter(school=school, user__in=ids).prefetch_related("roles")
    for m in memberships:
        keys = {role.key for role in m.roles.all()} - {PARENT}
        if STUDENT in keys:
            people[m.user_id]["role"] = "student"
        elif DIRECTOR in keys:
            people[m.user_id]["role"] = "director"
        elif keys == {"teacher"}:
            people[m.user_id]["role"] = "teacher"
        else:
            people[m.user_id]["role"] = "staff"
    for staff in StaffMember.objects.filter(school=school, user__in=ids):
        people[staff.user_id]["detail"] = staff.position
    students = {
        s.pk: s.user_id for s in Student.objects.filter(school=school, user__in=ids).only("id", "user_id")
    }
    for e in (
        Enrollment.objects.filter(student__in=students, status=Enrollment.Status.ACTIVE)
        .select_related("class_group")
        .order_by("academic_year__start_date")
    ):
        people[students[e.student_id]]["detail"] = e.class_group.name
    return people


UNKNOWN: dict[str, Any] = {"id": None, "name": "", "role": "former", "detail": ""}


def person(people: dict[int, dict[str, Any]], user_id: int | None) -> dict[str, Any]:
    return people.get(user_id, UNKNOWN) if user_id is not None else UNKNOWN
