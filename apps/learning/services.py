from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _
from rest_framework.exceptions import ValidationError

from apps.accounts.models import Membership, User
from apps.audit import services as audit
from apps.enrollments.models import Enrollment
from apps.notifications.models import Kind
from apps.notifications.services import notify, staff_user

from .models import Homework, Reply, Submission, Topic


def _course_params(course) -> dict[str, str]:
    return {"subject": course.subject.name, "class_name": course.class_group.name}


def _class_accounts(course) -> list[User]:
    """The students of the class who can sign in."""
    return list(
        User.objects.filter(
            pk__in=Enrollment.objects.filter(
                class_group=course.class_group_id, status=Enrollment.Status.ACTIVE
            ).values("student__user"),
            memberships__in=Membership.objects.filter(school=course.school_id, is_active=True),
        )
    )


def homework_link(homework: Homework) -> str:
    return f"/courses/{homework.class_subject_id}/homework/{homework.pk}"


def set_attachment(instance, file) -> None:
    """Replace (or, with None, remove) the file of a homework or a submission."""
    if instance.attachment:
        old, storage = instance.attachment.name, instance.attachment.storage
        transaction.on_commit(lambda: storage.delete(old))
    instance.attachment = file or ""
    instance.attachment_name = (file.name if file else "")[:200]


def announce_homework(homework: Homework) -> None:
    """Tell the class about new homework."""
    course = homework.class_subject
    due = timezone.localtime(homework.due_at, ZoneInfo(homework.school.timezone))
    notify(
        homework.school,
        _class_accounts(course),
        Kind.HOMEWORK,
        message="homework_new",
        params={**_course_params(course), "title": homework.title, "date": f"{due:%d/%m/%Y}"},
        link=homework_link(homework),
        key=f"homework:{homework.pk}",
    )


@transaction.atomic
def delete_homework(homework: Homework, *, request) -> None:
    if homework.online and homework.submissions.exists():
        raise ValidationError(
            _("Students have already handed in their work: this homework can no longer be deleted.")
        )
    audit.record(
        "delete",
        request=request,
        instance=homework,
        module="learning",
        summary=f"Deleted homework: {homework}",
        old=audit.snapshot(homework),
    )
    if homework.attachment:
        set_attachment(homework, None)
    homework.delete()


@transaction.atomic
def submit(homework: Homework, student, *, text: str, file) -> Submission:
    """Hand in (or hand in again, until the teacher has commented)."""
    submission = Submission.objects.select_for_update().filter(homework=homework, student=student).first()
    if submission is not None and submission.reviewed_at is not None:
        raise ValidationError(_("Your teacher has already commented on this work."))
    if homework.online and not text.strip() and file is None and not (submission and submission.attachment):
        raise ValidationError({"text": [_("Write your answer or add a file.")]})
    if submission is None:
        submission = Submission(
            school=homework.school, homework=homework, student=student, created_by=student.user
        )
    submission.text = text.strip() if homework.online else ""
    if file is not None and homework.online:
        set_attachment(submission, file)
    submission.submitted_at = timezone.now()
    submission.save()
    return submission


@transaction.atomic
def withdraw(homework: Homework, student) -> None:
    """Take the work back (or untick "done"), as long as the teacher has not commented on it."""
    submission = Submission.objects.select_for_update().filter(homework=homework, student=student).first()
    if submission is None:
        return
    if submission.reviewed_at is not None:
        raise ValidationError(_("Your teacher has already commented on this work."))
    if submission.attachment:
        set_attachment(submission, None)
    submission.delete()


def review(submission: Submission, feedback: str, *, actor) -> Submission:
    """The teacher's comment. The student is told the first time, not at every correction of it."""
    first = submission.reviewed_at is None
    submission.feedback = feedback.strip()
    submission.reviewed_at = submission.reviewed_at or timezone.now()
    submission.save(update_fields=["feedback", "reviewed_at", "updated_at"])
    homework = submission.homework
    if first:
        notify(
            submission.school,
            [submission.student.user],
            Kind.HOMEWORK,
            message="homework_reviewed",
            params={**_course_params(homework.class_subject), "title": homework.title},
            link=homework_link(homework),
            key=f"homework-review:{submission.pk}",
            exclude=actor,
        )
    return submission


# --- forum ------------------------------------------------------------------------------------


def announce_topic(topic: Topic) -> None:
    """A new question in a course: its teacher is told. The school's forum tells nobody."""
    course = topic.class_subject
    if course is None:
        return
    notify(
        topic.school,
        [staff_user(course.teacher)],
        Kind.FORUM,
        message="forum_topic",
        params={
            **_course_params(course),
            "title": topic.title,
            "author": topic.created_by.full_name if topic.created_by else "",
        },
        link=f"/forum/{topic.pk}",
        key=f"topic:{topic.pk}",
        exclude=topic.created_by,
    )


@transaction.atomic
def reply(topic: Topic, author: User, body: str) -> Reply:
    if topic.closed:
        raise ValidationError(_("This discussion is closed."))
    created = Reply.objects.create(topic=topic, author=author, body=body.strip())
    Topic.objects.filter(pk=topic.pk).update(last_activity_at=created.created_at)
    # Whoever took part, if they are still in the school.
    involved = {topic.created_by_id, *topic.replies.values_list("author", flat=True)} - {None}
    people = User.objects.filter(
        pk__in=involved, memberships__in=Membership.objects.filter(school=topic.school_id, is_active=True)
    )
    notify(
        topic.school,
        people,
        Kind.FORUM,
        message="forum_reply",
        params={"title": topic.title, "author": author.full_name, "excerpt": created.body[:200]},
        link=f"/forum/{topic.pk}",
        key=f"reply:{created.pk}",
        exclude=author,
    )
    return created


@transaction.atomic
def mark_answer(topic: Topic, reply_id: int) -> None:
    """One answer per topic; marking it again removes the mark."""
    chosen = topic.replies.filter(pk=reply_id).first()
    if chosen is None:
        raise ValidationError(_("This reply no longer exists."))
    topic.replies.filter(is_answer=True).update(is_answer=False)
    if not chosen.is_answer:
        topic.replies.filter(pk=reply_id).update(is_answer=True)


@transaction.atomic
def delete_reply(reply: Reply, *, request) -> None:
    audit.record(
        "delete",
        request=request,
        instance=reply,
        module="learning",
        summary=f"Deleted a forum reply in: {reply.topic.title}",
        old={"body": reply.body, "author": reply.author_id},
    )
    reply.delete()
