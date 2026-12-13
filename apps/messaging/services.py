"""Who may write to whom, always inside one school.

Staff write to anyone in the school, and — with `messages.broadcast` — to whole groups. A student writes to
their teachers, their class and the school office, and may always answer a message they received.
"""

from collections.abc import Callable
from functools import partial
from typing import Any

from django.db import transaction
from django.db.models import Q
from django.utils.translation import gettext as _
from rest_framework.exceptions import ValidationError

from apps.academics.models import ClassGroup
from apps.academics.services import current_year
from apps.accounts.models import Membership, User
from apps.accounts.permissions_registry import DIRECTOR, STUDENT
from apps.enrollments.models import Enrollment
from apps.learning.scoping import current_enrollment
from apps.people.models import StaffMember

from .models import Message, MessageRecipient

BROADCAST = "messages.broadcast"
EVERYONE, STUDENTS, TEACHERS, STAFF = "everyone", "students", "teachers", "staff"
CLASS, MY_TEACHERS, OFFICE, USER = "class", "my_teachers", "office", "user"
KINDS = [EVERYONE, STUDENTS, TEACHERS, STAFF, CLASS, MY_TEACHERS, OFFICE, USER]
MAX_INDIVIDUALS = 100


def _members(school):
    """Everyone who can sign in to the school and use the mailbox (parents have no portal yet)."""
    return Membership.objects.filter(school=school, is_active=True, user__is_active=True).exclude(
        roles__key="parent"
    )


def _staff(school):
    return _members(school).exclude(roles__key=STUDENT).values("user")


def _students(school):
    return _members(school).filter(roles__key=STUDENT).values("user")


def _teachers(school):
    return StaffMember.objects.filter(
        school=school,
        status=StaffMember.Status.ACTIVE,
        staff_type=StaffMember.StaffType.TEACHER,
        user__in=_staff(school),
    ).values("user")


def _class(school, class_id: int | None):
    return Enrollment.objects.filter(
        school=school,
        class_group=class_id,
        status=Enrollment.Status.ACTIVE,
        student__user__in=_students(school),
    ).values("student__user")


def _office(school):
    return _members(school).filter(roles__key__in=[DIRECTOR, "admin_staff"]).values("user")


def _my_teachers(school, enrollment: Enrollment | None):
    if enrollment is None:
        return StaffMember.objects.none().values("user")
    class_group = enrollment.class_group_id
    return (
        StaffMember.objects.filter(school=school, user__in=_staff(school))
        .filter(Q(class_subjects__class_group=class_group) | Q(homeroom_classes=class_group))
        .values("user")
    )


def allowed_audiences(request) -> list[dict[str, Any]]:
    """The groups the signed-in person may write to, each with how many people it reaches."""
    school = request.school

    def group(kind: str, users, *, id: int | None = None, label: str = "") -> dict[str, Any]:
        count = User.objects.filter(pk__in=users).exclude(pk=request.user.pk).count()
        return {"kind": kind, "id": id, "label": label, "count": count}

    if request.is_student:
        enrollment = current_enrollment(request)
        groups = [group(MY_TEACHERS, _my_teachers(school, enrollment)), group(OFFICE, _office(school))]
        if enrollment is not None:
            class_group = enrollment.class_group
            groups.insert(
                1, group(CLASS, _class(school, class_group.pk), id=class_group.pk, label=class_group.name)
            )
        return groups
    if BROADCAST not in request.permission_codes:
        return []
    classes = ClassGroup.objects.filter(school=school, academic_year=current_year(school)).order_by(
        "level__order", "name"
    )
    return [
        group(EVERYONE, _members(school).values("user")),
        group(STUDENTS, _students(school)),
        group(TEACHERS, _teachers(school)),
        group(STAFF, _staff(school)),
        *(group(CLASS, _class(school, c.pk), id=c.pk, label=c.name) for c in classes),
    ]


def reachable_people(request):
    """The individuals the signed-in person may write to."""
    school = request.school
    people = User.objects.exclude(pk=request.user.pk).order_by("last_name", "first_name", "pk")
    if not request.is_student:
        return people.filter(pk__in=_members(school).values("user"))
    enrollment = current_enrollment(request)
    allowed = Q(pk__in=_my_teachers(school, enrollment)) | Q(pk__in=_office(school))
    if enrollment is not None:
        allowed |= Q(pk__in=_class(school, enrollment.class_group_id))
    return people.filter(allowed)


def _resolve(request, audiences: list[dict]) -> tuple[set[int], list[dict[str, Any]]]:
    """Turn the chosen groups and people into user ids, refusing anything outside the sender's reach."""
    school = request.school
    allowed = {(g["kind"], g["id"]): g for g in allowed_audiences(request)}
    users: set[int] = set()
    kept: list[dict[str, Any]] = []
    people = [a["id"] for a in audiences if a["kind"] == USER]
    if len(people) > MAX_INDIVIDUALS:
        raise ValidationError({"to": [_("Write to a group instead of so many people one by one.")]})
    found = {u.pk: u for u in reachable_people(request).filter(pk__in=people)}
    for audience in audiences:
        kind, pk = audience["kind"], audience.get("id")
        if kind == USER:
            user = found.get(pk)
            if user is None:
                raise ValidationError({"to": [_("You cannot write to this person.")]})
            users.add(user.pk)
            kept.append({"kind": kind, "id": user.pk, "label": user.full_name})
            continue
        chosen = allowed.get((kind, pk if kind == CLASS else None))
        if chosen is None:
            raise ValidationError({"to": [_("You cannot write to this group.")]})
        members: dict[str, Callable[[], Any]] = {
            EVERYONE: lambda: _members(school).values("user"),
            STUDENTS: lambda: _students(school),
            TEACHERS: lambda: _teachers(school),
            STAFF: lambda: _staff(school),
            OFFICE: lambda: _office(school),
            CLASS: partial(_class, school, pk),
            MY_TEACHERS: lambda: _my_teachers(school, current_enrollment(request)),
        }
        users.update(User.objects.filter(pk__in=members[kind]()).values_list("pk", flat=True))
        kept.append({"kind": kind, "id": chosen["id"], "label": chosen["label"]})
    users.discard(request.user.pk)
    return users, kept


def visible_messages(request):
    """What one sent, and what one received, in this school."""
    me = request.user
    mine = Q(sender=me, sender_deleted_at__isnull=True) | Q(
        pk__in=MessageRecipient.objects.filter(user=me, deleted_at__isnull=True).values("message")
    )
    return Message.objects.filter(mine, school=request.school)


@transaction.atomic
def send(
    request, *, subject: str, body: str, audiences: list[dict], reply_to: Message | None, file
) -> Message:
    if reply_to is not None:
        # An answer goes to whoever wrote the message: having received it is reason enough.
        sender = reply_to.sender
        if sender is None or not _members(request.school).filter(user=sender).exists():
            raise ValidationError({"to": [_("This person is no longer in the school.")]})
        if sender.pk == request.user.pk:
            users, kept = (
                set(
                    reply_to.recipients.filter(user__in=_members(request.school).values("user")).values_list(
                        "user", flat=True
                    )
                ),
                reply_to.audiences,
            )
        else:
            users, kept = {sender.pk}, [{"kind": USER, "id": sender.pk, "label": sender.full_name}]
    else:
        users, kept = _resolve(request, audiences)
    if not users:
        raise ValidationError({"to": [_("Nobody in this selection can receive messages yet.")]})
    message = Message.objects.create(
        school=request.school,
        sender=request.user,
        thread_id=(reply_to.thread_id or reply_to.pk) if reply_to is not None else None,
        subject=subject.strip(),
        body=body.strip(),
        audiences=kept,
        attachment=file or "",
        attachment_name=(file.name if file else "")[:200],
    )
    MessageRecipient.objects.bulk_create(
        [MessageRecipient(message=message, user_id=pk) for pk in sorted(users)], batch_size=500
    )
    return message
