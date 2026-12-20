"""The parent portal: one's own children, and nothing a parent should not read."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.assessments.models import Assessment, Grade, Gradebook, GradeCategory
from apps.attendance.models import AttendanceRecord, ClassRegister
from apps.learning.models import Homework, Submission
from apps.people.services import archive_student, give_guardian_login, link_guardian, unlink_guardian

pytestmark = pytest.mark.django_db
URL = "/api/v1/children/"


@pytest.fixture
def family(school, make_class, make_course, make_pupil, client_for):
    """Fatou has two daughters in 7ème A; Binta Bah, in the same class, is someone else's."""

    class Family:
        pass

    f = Family()
    f.class_group = make_class()
    f.course = make_course(f.class_group)
    f.awa, _user = make_pupil(f.class_group, "Awa", date_of_birth=date(2013, 5, 4))
    f.mimi, _none = make_pupil(f.class_group, "Mimi", login=False)
    f.binta, _user = make_pupil(f.class_group, "Binta", "Bah")
    f.link = link_guardian(
        f.awa,
        guardian_data={"first_name": "Fatou", "last_name": "Diallo", "phone": "620"},
        relationship="mother",
    )
    f.guardian = f.link.guardian
    link_guardian(f.mimi, guardian=f.guardian, relationship="mother")
    give_guardian_login(f.guardian)
    f.api = client_for(f.guardian.user, school)
    return f


def absent(school, student, day=date(2026, 10, 5), **extra):
    enrollment = student.enrollments.get()
    register, _created = ClassRegister.objects.get_or_create(
        school=school, class_group=enrollment.class_group, date=day
    )
    data = {"status": "absent", **extra}
    return AttendanceRecord.objects.create(school=school, register=register, enrollment=enrollment, **data)


def mark(school, family, student, score):
    term = family.class_group.academic_year.terms.first()
    book, _created = Gradebook.objects.get_or_create(school=school, class_subject=family.course, term=term)
    category, _created = GradeCategory.objects.get_or_create(
        school=school, gradebook=book, name="Compositions"
    )
    test, _created = Assessment.objects.get_or_create(
        school=school, gradebook=book, category=category, name="Composition 1"
    )
    Grade.objects.create(
        school=school, assessment=test, enrollment=student.enrollments.get(), score=Decimal(score)
    )


def test_a_card_for_each_of_ones_children(school, family):
    absent(school, family.awa)
    absent(school, family.binta)
    rows = family.api.get(URL).data
    assert [r["first_name"] for r in rows] == ["Awa", "Mimi"]
    awa = rows[0]
    assert (awa["absent"], awa["late"], awa["relationship"]) == (1, 0, "mother")
    assert awa["latest"] is None
    assert awa["card"]["student_number"] == family.awa.student_number
    assert awa["card"]["class_name"] == "7ème A"
    assert awa["card"]["academic_year_name"] == "2026-2027"
    assert awa["card"]["date_of_birth"] == "2013-05-04"


def test_never_someone_elses_child(family):
    for page in ("attendance", "results", "homework", "card"):
        assert family.api.get(f"{URL}{family.awa.pk}/{page}/").status_code == 200, page
        assert family.api.get(f"{URL}{family.binta.pk}/{page}/").status_code == 404, page


def test_unlinked_means_gone_at_once(family):
    unlink_guardian(family.link)
    assert [r["first_name"] for r in family.api.get(URL).data] == ["Mimi"]
    assert family.api.get(f"{URL}{family.awa.pk}/attendance/").status_code == 404


def test_a_child_who_left_the_school_is_no_longer_shown(family):
    family.mimi.enrollments.update(status="withdrawn")
    assert next(r for r in family.api.get(URL).data if r["id"] == family.mimi.pk)["card"]["class_name"] == ""
    assert family.api.get(f"{URL}{family.mimi.pk}/homework/").data == []
    assert family.api.get(f"{URL}{family.mimi.pk}/results/").data == {"results": None, "courses": []}
    archive_student(family.mimi)
    assert [r["first_name"] for r in family.api.get(URL).data] == ["Awa"]


def test_absences_without_the_notes_of_the_staff(school, family):
    absent(school, family.awa, note="Situation familiale difficile")
    absent(school, family.awa, date(2026, 10, 6), status="late", minutes_late=20)
    answer = family.api.get(f"{URL}{family.awa.pk}/attendance/")
    assert (answer.data["absent"], answer.data["late"], answer.data["days"]) == (1, 1, 2)
    assert answer.data["events"][0]["minutes_late"] == 20
    assert "note" not in answer.data["events"][0]
    assert "difficile" not in answer.content.decode()


def test_marks_once_published(school, family):
    mark(school, family, family.awa, "14.5")
    mark(school, family, family.binta, "9")
    url = f"{URL}{family.awa.pk}/results/"
    assert family.api.get(url).data["courses"][0]["marks"] == []
    assert family.api.get(URL).data[0]["latest"] is None
    Gradebook.objects.update(status=Gradebook.Status.PUBLISHED)
    assert Decimal(family.api.get(url).data["courses"][0]["marks"][0]["mark"]) == Decimal("14.5")
    latest = family.api.get(URL).data[0]["latest"]
    assert Decimal(latest["average"]) == Decimal("14.5")
    assert Decimal(latest["out_of"]) == Decimal("20")


def test_homework_and_whether_it_is_done(school, family):
    now = timezone.now()

    def give(title, days):
        return Homework.objects.create(
            school=school, class_subject=family.course, title=title, due_at=now + timedelta(days=days)
        )

    done = give("Fait", 1)
    for title, days in (("En retard", -2), ("À faire", 3), ("Ancien", -40)):
        give(title, days)
    Submission.objects.create(
        school=school, homework=done, student=family.awa, feedback="Attention à l'orthographe"
    )
    answer = family.api.get(f"{URL}{family.awa.pk}/homework/")
    assert {h["title"]: h["status"] for h in answer.data} == {
        "En retard": "late",
        "Fait": "done",
        "À faire": "todo",
    }
    assert "orthographe" not in answer.content.decode()
    awa, mimi = family.api.get(URL).data
    assert (awa["homework_due"], awa["homework_late"]) == (1, 1)
    assert (mimi["homework_due"], mimi["homework_late"]) == (2, 0)
    # Without a sign-in of her own, Mimi cannot say what she has done.
    assert {h["status"] for h in family.api.get(f"{URL}{family.mimi.pk}/homework/").data} == {None}


def test_the_id_card_to_print(family, client_for, school):
    answer = family.api.get(f"{URL}{family.awa.pk}/card/")
    assert answer["Content-Type"] == "application/pdf"
    student = client_for(family.awa.user, school)
    assert student.get("/api/v1/my-card/").data["student_number"] == family.awa.student_number
    assert student.get("/api/v1/my-card/pdf/")["Content-Type"] == "application/pdf"
    assert student.get(URL).status_code == 403
    assert family.api.get("/api/v1/my-card/").status_code == 403


def test_a_teacher_sees_the_school_and_their_own_child(school, family, make_member, client_for):
    teacher = make_member(school, "teacher", email="mariama@test.local")
    api = client_for(teacher, school)
    assert api.get(URL).data == []
    link = link_guardian(
        family.binta,
        guardian_data={"first_name": "Mariama", "last_name": "Bah", "email": "mariama@test.local"},
        relationship="mother",
    )
    give_guardian_login(link.guardian)
    assert [r["first_name"] for r in api.get(URL).data] == ["Binta"]
    assert api.get(f"{URL}{family.awa.pk}/results/").status_code == 404
    assert api.get("/api/v1/classes/").status_code == 200


def test_a_parent_of_another_school_stays_there(other_school, family, client_for):
    assert client_for(family.guardian.user, other_school).get(URL).status_code == 404
