"""Who may write to whom, always inside one school.

Staff write to anyone in the school, and — with `messages.broadcast` — to whole groups. A student writes to
their teachers, their class and the school office, and may always answer a message they received.
"""

from collections.abc import Callable
from functools import partial
from typing import Any

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from django.utils.translation import gettext as _
from rest_framework.exceptions import ValidationError

from apps.academics.models import ClassGroup
from apps.academics.services import current_year
from apps.accounts.models import Membership, User
from apps.accounts.permissions_registry import DIRECTOR, STUDENT
from apps.enrollments.models import Enrollment
from apps.learning.scoping import current_enrollment
from apps.people.models import StaffMember

from .models import Message, MessageDraft, MessageRecipient

BROADCAST = "messages.broadcast"
EVERYONE, STUDENTS, TEACHERS, STAFF = "everyone", "students", "teachers", "staff"
CLASS, MY_TEACHERS, OFFICE, USER = "class", "my_teachers", "office", "user"
KINDS = [EVERYONE, STUDENTS, TEACHERS, STAFF, CLASS, MY_TEACHERS, OFFICE, USER]
MAX_INDIVIDUALS = 100
# "Reply all" to a group one may not write to names its members one by one, up to this many.
MAX_EXPANDED = 30
INBOX, FLAGGED, SENT, ARCHIVE, DELETED, ALL = "inbox", "flagged", "sent", "archive", "deleted", "all"
BOXES = [INBOX, FLAGGED, SENT, ARCHIVE, DELETED, ALL]
ACTIONS = ["read", "unread", "flag", "unflag", "archive", "inbox", "delete", "restore", "purge"]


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


def _resolve(request, audiences: list[dict], also=frozenset()) -> tuple[set[int], list[dict[str, Any]]]:
    """Turn the chosen groups and people into user ids, refusing anything outside the sender's reach.
    `also`: the people of the message being answered, whom one may always write back to."""
    school = request.school
    allowed = {(g["kind"], g["id"]): g for g in allowed_audiences(request)}
    users: set[int] = set()
    kept: list[dict[str, Any]] = []
    people = [a["id"] for a in audiences if a["kind"] == USER]
    if len(people) > MAX_INDIVIDUALS:
        raise ValidationError({"to": [_("Write to a group instead of so many people one by one.")]})
    reach = Q(pk__in=reachable_people(request).values("pk")) | Q(
        pk__in=_members(school).filter(user__in=also).values("user")
    )
    found = {u.pk: u for u in User.objects.filter(reach, pk__in=people)}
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


def received(request):
    """The signed-in person's own copies in this school."""
    return MessageRecipient.objects.filter(
        user=request.user, message__school=request.school, purged_at__isnull=True
    )


def _sent(request):
    return Message.objects.filter(sender=request.user, school=request.school, sender_purged_at__isnull=True)


def visible_messages(request):
    """What one sent, and what one received, in this school — until deleted for good."""
    return Message.objects.filter(
        Q(sender=request.user, sender_purged_at__isnull=True) | Q(pk__in=received(request).values("message")),
        school=request.school,
    )


def in_box(request, queryset, box: str):
    """The messages of one folder."""
    mine = received(request).filter(message=OuterRef("pk"))
    kept = mine.filter(deleted_at__isnull=True)
    sent = Q(sender=request.user, sender_deleted_at__isnull=True)
    conditions = {
        INBOX: Q(Exists(kept.filter(archived_at__isnull=True))),
        FLAGGED: Q(Exists(kept.filter(flagged=True))),
        SENT: sent,
        ARCHIVE: Q(Exists(kept.filter(archived_at__isnull=False))),
        DELETED: Q(Exists(mine.filter(deleted_at__isnull=False)))
        | Q(sender=request.user, sender_deleted_at__isnull=False),
        ALL: Q(Exists(kept)) | sent,
    }
    return queryset.filter(conditions.get(box, conditions[INBOX]))


def search(request, queryset, text: str):
    """Every word somewhere in the message: its text, its file, who wrote it — and, for one's own messages,
    who received them."""
    for word in text.replace("\x00", "").split()[:6]:
        people = MessageRecipient.objects.filter(message=OuterRef("pk")).filter(
            Q(user__first_name__icontains=word) | Q(user__last_name__icontains=word)
        )
        queryset = queryset.filter(
            Q(subject__icontains=word)
            | Q(body__icontains=word)
            | Q(attachment_name__icontains=word)
            | Q(sender__first_name__icontains=word)
            | Q(sender__last_name__icontains=word)
            | (Q(sender=request.user) & Q(Exists(people)))
        )
    return queryset


@transaction.atomic
def act(request, ids: list[int], action: str) -> None:
    """Sort one's own mailbox. Whatever is done here, nobody else's copy moves."""
    now = timezone.now()
    copies, sent = received(request).filter(message__in=ids), _sent(request).filter(pk__in=ids)
    match action:
        case "read":
            copies.filter(read_at__isnull=True).update(read_at=now)
        case "unread":
            copies.update(read_at=None)
        case "flag" | "unflag":
            copies.update(flagged=action == "flag")
        case "archive":
            copies.filter(deleted_at__isnull=True, archived_at__isnull=True).update(archived_at=now)
        case "inbox":
            copies.update(archived_at=None)
        case "delete":
            copies.filter(deleted_at__isnull=True).update(deleted_at=now)
            sent.filter(sender_deleted_at__isnull=True).update(sender_deleted_at=now)
        case "restore":
            copies.update(deleted_at=None)
            sent.update(sender_deleted_at=None)
        case "purge":
            purge(copies, sent)


def purge(copies, sent) -> None:
    """For good, and only from the "Deleted" folder."""
    now = timezone.now()
    copies.filter(deleted_at__isnull=False).update(purged_at=now)
    sent.filter(sender_deleted_at__isnull=False).update(sender_purged_at=now)


def empty_deleted(request) -> None:
    purge(received(request), _sent(request))


def unread_in_inbox(request) -> int:
    return (
        received(request)
        .filter(read_at__isnull=True, deleted_at__isnull=True, archived_at__isnull=True)
        .count()
    )


def _as_person(user) -> dict[str, Any]:
    return {"kind": USER, "id": user.pk, "label": user.full_name}


def reply_all(request, message: Message) -> dict[str, list[dict[str, Any]]]:
    """Who "Reply all" goes to: the author and the others, as far as one may write to them."""
    me = request.user
    if message.sender_id == me.pk:
        return {"to": message.audiences, "cc": message.cc}
    groups = {(g["kind"], g["id"]) for g in allowed_audiences(request)}
    reachable = reachable_people(request)
    author = _members(request.school).filter(user=message.sender_id).select_related("user").first()
    to = [_as_person(author.user)] if author is not None else []
    taken, closed = {me.pk, message.sender_id}, False

    def keep(audiences) -> list[dict[str, Any]]:
        nonlocal closed
        kept = []
        people = reachable.in_bulk([a["id"] for a in audiences if a["kind"] == USER])
        for audience in audiences:
            if audience["kind"] == USER:
                if audience["id"] in people and audience["id"] not in taken:
                    taken.add(audience["id"])
                    kept.append(_as_person(people[audience["id"]]))
            elif (audience["kind"], audience["id"]) in groups:
                kept.append(audience)
            else:
                closed = True
        return kept

    to += keep(message.audiences)
    cc = keep(message.cc)
    # A group only its author may write to ("my teachers"): staff answer its members by name.
    if closed and not request.is_student:
        others = reachable.filter(pk__in=message.recipients.values("user")).exclude(pk__in=taken)
        if others.count() <= MAX_EXPANDED:
            to += [_as_person(user) for user in others]
    return {"to": to, "cc": cc}


def _answered(request, reply_to: Message) -> tuple[set[int], list[dict[str, Any]]]:
    """A plain answer goes to whoever wrote the message: having received it is reason enough."""
    sender = reply_to.sender
    if sender is None or not _members(request.school).filter(user=sender).exists():
        raise ValidationError({"to": [_("This person is no longer in the school.")]})
    if sender.pk != request.user.pk:
        return {sender.pk}, [_as_person(sender)]
    still_here = reply_to.recipients.filter(user__in=_members(request.school).values("user"))
    return set(still_here.values_list("user", flat=True)), reply_to.audiences


@transaction.atomic
def send(
    request,
    *,
    subject: str,
    body: str,
    audiences: list[dict],
    cc: list[dict] | None = None,
    reply_to: Message | None = None,
    forward_of: Message | None = None,
    file=None,
    draft: int | None = None,
) -> Message:
    if reply_to is not None and not audiences:
        users, kept = _answered(request, reply_to)
        copied: list[dict[str, Any]] = []
    else:
        also: set[int] = set()
        if reply_to is not None and reply_to.sender_id == request.user.pk:
            also = set(reply_to.recipients.values_list("user", flat=True))
        elif reply_to is not None and reply_to.sender_id is not None:
            also = {reply_to.sender_id}
        users, kept = _resolve(request, audiences, also)
        copies, copied = _resolve(request, cc or [], also)
        users |= copies
    if not users:
        raise ValidationError({"to": [_("Nobody in this selection can receive messages yet.")]})
    message = Message(
        school=request.school,
        sender=request.user,
        thread_id=(reply_to.thread_id or reply_to.pk) if reply_to is not None else None,
        subject=subject.strip(),
        body=body.strip(),
        audiences=kept,
        cc=copied,
        attachment=file or "",
        attachment_name=(file.name if file else "")[:200],
    )
    if file is None and forward_of is not None and forward_of.attachment:
        # The same stored file, not a second copy of it.
        message.attachment = forward_of.attachment.name
        message.attachment_name = forward_of.attachment_name
    message.save()
    MessageRecipient.objects.bulk_create(
        [MessageRecipient(message=message, user_id=pk) for pk in sorted(users)], batch_size=500
    )
    if draft is not None:
        drafts(request).filter(pk=draft).delete()
    return message


def drafts(request):
    return MessageDraft.objects.filter(user=request.user, school=request.school)
