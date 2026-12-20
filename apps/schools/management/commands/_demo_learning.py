"""Demo content for the courses, the forum and the internal mail of one class: a few students with a sign-in,
homework (some handed in), questions and answers, a message. Skipped if the school already has homework."""

import random
from datetime import datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from django.utils import timezone

from apps.academics.models import ClassGroup
from apps.academics.services import current_year
from apps.accounts.models import User
from apps.assessments.models import Assessment, Grade, Gradebook, GradeCategory
from apps.learning.models import Homework, Reply, Submission, Topic
from apps.messaging.models import Message, MessageRecipient
from apps.people.models import StudentGuardian
from apps.people.services import give_guardian_login, give_student_login

FR: dict[str, Any] = {
    "homework": [
        ("Exercices 4 à 9, page 42", "Rédigez les solutions avec toutes les étapes du calcul.", 2, True),
        ("Réviser le chapitre 3", "Relisez le cours et préparez deux questions pour la classe.", 4, False),
        ("Exposé : un personnage historique", "Une page, avec vos sources.", 6, True),
        ("Dissertation", "Deux pages sur le thème vu en classe.", 13, True),
    ],
    "questions": [
        (
            True,
            "Je ne comprends pas l'exercice 6",
            "Bonjour, dans l'exercice 6, faut-il d'abord réduire au même dénominateur ?",
            "Oui, c'est la bonne première étape. Regarde l'exemple 2 du cours, page 39.",
        ),
        (
            True,
            "Le contrôle porte sur quels chapitres ?",
            "Est-ce que le chapitre 4 est au programme du prochain contrôle ?",
            None,
        ),
        (
            False,
            "Club de lecture du mercredi",
            "Qui serait intéressé par un club de lecture le mercredi après-midi à la bibliothèque ?",
            "Très bonne idée. Je peux réserver la salle de 15 h à 16 h 30.",
        ),
    ],
    "message": (
        "Matériel pour la semaine prochaine",
        "Bonjour à tous,\n\n"
        "Pensez à apporter votre règle, votre compas et votre cahier d'exercices lundi.\n\n"
        "Bonne fin de semaine !",
    ),
    "test": "Devoir surveillé 1",
    "tests": "Devoirs surveillés",
    "feedback": "Bon travail, les étapes sont claires.",
    "work": "Voici mes réponses aux exercices 4 à 9.",
}
EN: dict[str, Any] = {
    "homework": [
        ("Exercises 4 to 9, page 42", "Write your solutions with every step of the working.", 2, True),
        ("Revise chapter 3", "Read the lesson again and prepare two questions for the class.", 4, False),
        ("Presentation: a historical figure", "One page, with your sources.", 6, True),
        ("Essay", "Two pages on the theme we discussed in class.", 13, True),
    ],
    "questions": [
        (
            True,
            "I do not understand exercise 6",
            "Hello, in exercise 6, do we first find a common denominator?",
            "Yes, that is the right first step. Look at example 2 of the lesson, page 39.",
        ),
        (
            True,
            "Which chapters are in the test?",
            "Is chapter 4 part of the next test?",
            None,
        ),
        (
            False,
            "Wednesday reading club",
            "Who would like a reading club on Wednesday afternoons in the library?",
            "Great idea. I can book the room from 3 to 4.30 pm.",
        ),
    ],
    "message": (
        "What to bring next week",
        "Hello everyone,\n\n"
        "Please bring your ruler, compass and exercise book on Monday.\n\n"
        "Have a good weekend!",
    ),
    "test": "Class test 1",
    "tests": "Class tests",
    "feedback": "Good work, the steps are clear.",
    "work": "Here are my answers to exercises 4 to 9.",
}


def _class_with_an_online_teacher(school, year) -> ClassGroup | None:
    classes = ClassGroup.objects.filter(school=school, academic_year=year, enrollments__status="active")
    return (
        classes.filter(class_subjects__teacher__user__isnull=False).order_by("level__order", "name").first()
        or classes.order_by("level__order", "name").first()
    )


def _marks(school, courses, enrollments, term, data, rnd, today) -> None:
    """One published test in the first courses (the others stay as they are)."""
    for course in courses:
        book, _created = Gradebook.objects.get_or_create(school=school, class_subject=course, term=term)
        if book.assessments.exists():
            continue
        category = GradeCategory.objects.create(school=school, gradebook=book, name=data["tests"])
        test = Assessment.objects.create(
            school=school,
            gradebook=book,
            category=category,
            name=data["test"],
            date=today - timedelta(days=21),
        )
        Grade.objects.bulk_create(
            Grade(
                school=school,
                assessment=test,
                enrollment=e,
                score=Decimal(rnd.randint(16, 37)) / 2,
            )
            for e in enrollments
        )
        Gradebook.objects.filter(pk=book.pk).update(
            status=Gradebook.Status.PUBLISHED, published_at=timezone.now()
        )


def seed_parent(school, *, student_username: str, username: str, password: str) -> None:
    """A sign-in for the main parent of the demo student, so someone can open the parent portal."""
    if User.objects.filter(username=username).exists():
        return
    link = StudentGuardian.objects.filter(school=school, student__user__username=student_username).first()
    if link is None:
        return
    give_guardian_login(link.guardian)
    user = link.guardian.user
    user.username = username
    user.set_password(password)
    user.must_change_password = False
    user.save()


def seed_learning(school, out, *, account: tuple[str, str] | None = None) -> None:
    """`account`: (username, password) for the first student, so someone can sign in as a student."""
    year = current_year(school)
    if year is None or Homework.objects.filter(school=school).exists():
        return
    class_group = _class_with_an_online_teacher(school, year)
    if class_group is None:
        return
    data = FR if school.default_language == "fr" else EN
    rnd = random.Random(f"learning-{school.code}")  # noqa: S311 - reproducible demo data, not security
    today = timezone.localdate()
    now = timezone.now()
    zone = ZoneInfo(school.timezone)

    enrollments = list(
        class_group.enrollments.filter(status="active").select_related("student").order_by("id")
    )
    students = [e.student for e in enrollments[:5]]
    for student in students:
        if student.user_id is None:
            give_student_login(student)
    if account is not None and not User.objects.filter(username=account[0]).exists():
        user = students[0].user
        user.username = account[0]
        user.set_password(account[1])
        user.must_change_password = False
        user.save()

    courses = sorted(
        class_group.class_subjects.select_related("subject", "teacher__user"),
        key=lambda c: (c.teacher is None or c.teacher.user_id is None, c.subject.name),
    )
    if not courses:
        return
    term = (
        year.terms.filter(start_date__lte=today, end_date__gte=today).first()
        or year.terms.order_by("order").first()
    )
    if term is not None:
        _marks(school, courses[:5], enrollments, term, data, rnd, today)

    for index, (title, instructions, days, online) in enumerate(data["homework"]):
        course = courses[index % min(3, len(courses))]
        homework = Homework.objects.create(
            school=school,
            class_subject=course,
            title=title,
            instructions=instructions,
            due_at=datetime.combine(today + timedelta(days=days), time(18, 0), zone),
            online=online,
            created_by=course.teacher.user if course.teacher else None,
        )
        if index == 0:
            for student in students[1:4]:
                Submission.objects.create(
                    school=school,
                    homework=homework,
                    student=student,
                    text=data["work"],
                    submitted_at=now - timedelta(hours=rnd.randint(2, 20)),
                    created_by=student.user,
                )
            homework.submissions.filter(student=students[1]).update(
                feedback=data["feedback"], reviewed_at=now
            )

    teacher = next((c.teacher.user for c in courses if c.teacher and c.teacher.user_id), None)
    for index, (in_course, title, body, answer) in enumerate(data["questions"]):
        asked = now - timedelta(days=index + 1, hours=3)
        topic = Topic.objects.create(
            school=school,
            class_subject=courses[0] if in_course else None,
            title=title,
            body=body,
            created_by=students[(index + 1) % len(students)].user,
            last_activity_at=asked,
        )
        Topic.objects.filter(pk=topic.pk).update(created_at=asked)
        if answer and teacher is not None:
            reply = Reply.objects.create(topic=topic, author=teacher, body=answer, is_answer=in_course)
            Reply.objects.filter(pk=reply.pk).update(created_at=asked + timedelta(hours=2))
            Topic.objects.filter(pk=topic.pk).update(last_activity_at=asked + timedelta(hours=2))

    if teacher is not None:
        subject, body = data["message"]
        message = Message.objects.create(
            school=school,
            sender=teacher,
            subject=subject,
            body=body,
            audiences=[{"kind": "class", "id": class_group.pk, "label": class_group.name}],
        )
        MessageRecipient.objects.bulk_create(
            MessageRecipient(message=message, user=student.user) for student in students
        )
    out.write(f"Courses, forum and mail: demo content in {class_group.name} ({school.code})")
