from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.learning.models import Homework, Submission, Topic
from apps.notifications.models import Notification

pytestmark = pytest.mark.django_db


@pytest.fixture
def world(school, make_class, make_course, make_staff, make_member, make_pupil, client_for):
    """Two classes, each with its maths teacher and one student; a Director."""

    class World:
        pass

    w = World()
    w.a, w.b = make_class("7ème A"), make_class("7ème B")
    w.teacher_user = make_member(school, "teacher", email="prof.a@test.local")
    w.other_user = make_member(school, "teacher", email="prof.b@test.local")
    w.teacher = make_staff("Mamadou", "Barry", user=w.teacher_user)
    w.other = make_staff("Fanta", "Camara", user=w.other_user)
    w.course, w.other_course = make_course(w.a, teacher=w.teacher), make_course(w.b, teacher=w.other)
    w.awa, w.awa_user = make_pupil(w.a, "Awa")
    w.binta, w.binta_user = make_pupil(w.b, "Binta")
    w.teacher_api = client_for(w.teacher_user, school)
    w.other_api = client_for(w.other_user, school)
    w.awa_api = client_for(w.awa_user, school)
    w.binta_api = client_for(w.binta_user, school)
    w.director_api = client_for(make_member(school, "director"), school)
    return w


def set_homework(api, course, **extra):
    data = {
        "class_subject": course.pk,
        "title": "Exercices 4 à 7",
        "due_at": (timezone.now() + timedelta(days=3)).isoformat(),
        **extra,
    }
    return api.post("/api/v1/homework/", data, format="json")


class TestCourses:
    def test_each_person_sees_their_courses(self, world):
        def ids(api):
            return {c["id"] for c in api.get("/api/v1/courses/").data}

        assert ids(world.awa_api) == {world.course.pk}
        assert ids(world.teacher_api) == {world.course.pk}
        assert ids(world.director_api) == {world.course.pk, world.other_course.pk}
        assert world.awa_api.get(f"/api/v1/courses/{world.other_course.pk}/").status_code == 404

    def test_the_card_says_what_matters(self, world):
        set_homework(world.teacher_api, world.course)
        card = world.awa_api.get("/api/v1/courses/").data[0]
        assert card["subject_name"] == "Mathématiques"
        assert card["teacher_name"] == "Mamadou Barry"
        assert card["teacher_user"] == world.teacher_user.pk
        assert card["homework_this_week"] == 1
        assert card["next_homework"]["title"] == "Exercices 4 à 7"
        assert card["mark"] is None
        assert card["can_manage"] is False

    def test_marks_show_only_once_published(self, school, year, world):
        from apps.assessments.models import Assessment, Grade, Gradebook, GradeCategory

        term = year.terms.first()
        book = Gradebook.objects.create(school=school, class_subject=world.course, term=term)
        category = GradeCategory.objects.create(school=school, gradebook=book, name="Compositions")
        test = Assessment.objects.create(
            school=school, gradebook=book, category=category, name="Composition 1", date=date(2026, 11, 3)
        )
        Grade.objects.create(
            school=school,
            assessment=test,
            enrollment=world.awa.enrollments.get(),
            score=Decimal("14.5"),
            comment="Bien",
        )
        url = f"/api/v1/courses/{world.course.pk}/"
        before = world.awa_api.get(url).data
        assert before["mark"] is None
        assert before["assessments"][0]["name"] == "Composition 1"
        assert (before["assessments"][0]["score"], before["assessments"][0]["comment"]) == (None, "")
        assert world.awa_api.get("/api/v1/my-results/").data["courses"][0]["marks"] == []

        Gradebook.objects.update(status=Gradebook.Status.PUBLISHED)
        after = world.awa_api.get(url).data
        assert Decimal(after["mark"]) == Decimal("14.5")
        assert Decimal(after["assessments"][0]["score"]) == Decimal("14.5")
        results = world.awa_api.get("/api/v1/my-results/").data
        assert Decimal(results["courses"][0]["marks"][0]["mark"]) == Decimal("14.5")
        assert Decimal(results["results"]["terms"][0]["average"]) == Decimal("14.5")
        # The teacher's own page never mixes in one student's score.
        assert world.teacher_api.get(url).data["assessments"][0]["score"] is None

    def test_a_student_who_left_the_class_sees_nothing(self, world):
        world.awa.enrollments.update(status="withdrawn")
        assert world.awa_api.get("/api/v1/courses/").data == []
        assert world.awa_api.get("/api/v1/my-results/").data == {"results": None, "courses": []}


class TestHomework:
    def test_set_by_the_teacher_and_announced_to_the_class(self, world):
        created = set_homework(world.teacher_api, world.course)
        assert created.status_code == 201
        assert created.data["expected"] == 1
        note = Notification.objects.get(user=world.awa_user)
        assert note.link == f"/courses/{world.course.pk}/homework/{created.data['id']}"
        assert not Notification.objects.filter(user=world.binta_user).exists()

    def test_only_in_ones_own_courses(self, world):
        assert set_homework(world.teacher_api, world.other_course).status_code == 400
        assert set_homework(world.awa_api, world.course).status_code == 403
        assert set_homework(world.director_api, world.course).status_code == 201

    def test_the_class_teacher_reads_but_does_not_change(self, world):
        world.a.class_teacher = world.other
        world.a.save()
        pk = set_homework(world.teacher_api, world.course).data["id"]
        assert world.other_api.get(f"/api/v1/homework/{pk}/").status_code == 200
        assert world.other_api.patch(f"/api/v1/homework/{pk}/", {"title": "x"}).status_code == 403
        assert world.other_api.delete(f"/api/v1/homework/{pk}/").status_code == 403
        assert world.other_api.get(f"/api/v1/homework/{pk}/submissions/").status_code == 403

    def test_not_in_the_past(self, world):
        past = (timezone.now() - timedelta(days=1)).isoformat()
        assert set_homework(world.teacher_api, world.course, due_at=past).status_code == 400

    def test_hand_in_review_and_lock(self, world):
        pk = set_homework(world.teacher_api, world.course).data["id"]
        url = f"/api/v1/homework/{pk}/submit/"
        assert world.awa_api.get(f"/api/v1/homework/{pk}/").data["status"] == "todo"
        assert world.awa_api.post(url, {}).status_code == 400  # nothing to hand in
        assert world.binta_api.post(url, {"text": "x"}).status_code == 404  # another class
        assert world.teacher_api.post(url, {"text": "x"}).status_code == 403

        file = SimpleUploadedFile("devoir.pdf", b"%PDF-1.4", content_type="application/pdf")
        done = world.awa_api.post(url, {"text": "Voici", "file": file}, format="multipart")
        assert done.data["status"] == "done"
        assert done.data["submission"]["attachment_name"] == "devoir.pdf"
        assert done.data["submission"]["late"] is False

        rows = world.teacher_api.get(f"/api/v1/homework/{pk}/submissions/").data
        submission = rows[0]["submission"]["id"]
        assert rows[0]["student_name"] == "Awa Diallo"
        download = world.teacher_api.get(f"/api/v1/submissions/{submission}/file/")
        assert download["Content-Disposition"].startswith("attachment")
        assert world.awa_api.get(f"/api/v1/submissions/{submission}/file/").status_code == 200
        assert world.binta_api.get(f"/api/v1/submissions/{submission}/file/").status_code == 404
        assert world.other_api.get(f"/api/v1/submissions/{submission}/file/").status_code == 404

        review = f"/api/v1/submissions/{submission}/review/"
        assert world.awa_api.post(review, {"feedback": "Parfait"}).status_code == 403
        assert world.teacher_api.post(review, {"feedback": "Très bien"}).status_code == 200
        mine = world.awa_api.get(f"/api/v1/homework/{pk}/").data["submission"]
        assert mine["feedback"] == "Très bien"
        assert world.awa_api.post(url, {"text": "autre"}).status_code == 400
        assert world.awa_api.delete(url).status_code == 400
        assert world.teacher_api.delete(f"/api/v1/homework/{pk}/").status_code == 400

    def test_homework_handed_in_class_is_only_ticked(self, world):
        pk = set_homework(world.teacher_api, world.course, online=False).data["id"]
        url = f"/api/v1/homework/{pk}/submit/"
        assert world.awa_api.post(url, {}).data["status"] == "done"
        assert world.awa_api.delete(url).data["status"] == "todo"
        assert not Submission.objects.exists()

    def test_files_are_checked(self, world):
        pk = set_homework(world.teacher_api, world.course).data["id"]
        page = SimpleUploadedFile("x.html", b"<script>", content_type="text/html")
        response = world.awa_api.post(
            f"/api/v1/homework/{pk}/submit/", {"text": "a", "file": page}, format="multipart"
        )
        assert response.status_code == 400

    def test_what_is_due_this_week(self, world):
        set_homework(world.teacher_api, world.course, title="Bientôt")
        late = (timezone.now() + timedelta(days=20)).isoformat()
        set_homework(world.teacher_api, world.course, title="Plus tard", due_at=late)
        window = {"due_to": (timezone.now() + timedelta(days=7)).isoformat()}
        rows = world.awa_api.get("/api/v1/homework/", window).data["results"]
        assert [h["title"] for h in rows] == ["Bientôt"]


class TestForum:
    def ask(self, api, course=None, **extra):
        data = {"title": "Théorème de Thalès", "body": "Je ne comprends pas.", **extra}
        if course is not None:
            data["class_subject"] = course.pk
        return api.post("/api/v1/forum/", data, format="json")

    def test_a_question_reaches_the_teacher_and_the_answer_comes_back(self, world):
        topic = self.ask(world.awa_api, world.course)
        assert topic.status_code == 201
        assert topic.data["author"] == {
            "id": world.awa_user.pk,
            "name": "Awa Diallo",
            "role": "student",
            "detail": "7ème A",
        }
        assert Notification.objects.filter(user=world.teacher_user, kind="forum").count() == 1
        url = f"/api/v1/forum/{topic.data['id']}/"
        answered = world.teacher_api.post(f"{url}reply/", {"body": "Regarde la page 42."})
        assert answered.data["replies"][0]["author"]["role"] == "teacher"
        assert Notification.objects.filter(user=world.awa_user, kind="forum").count() == 1
        reply = answered.data["replies"][0]["id"]
        marked = world.awa_api.post(f"{url}answer/{reply}/")
        assert marked.data["answered"] is True
        assert world.awa_api.get("/api/v1/forum/", {"show": "unanswered"}).data["count"] == 0

    def test_a_course_forum_stays_in_the_course(self, world):
        pk = self.ask(world.awa_api, world.course).data["id"]
        assert world.binta_api.get(f"/api/v1/forum/{pk}/").status_code == 404
        assert world.other_api.get(f"/api/v1/forum/{pk}/").status_code == 404
        assert world.binta_api.post(f"/api/v1/forum/{pk}/reply/", {"body": "x"}).status_code == 404
        assert self.ask(world.binta_api, world.course).status_code == 403

    def test_the_school_forum_is_shared(self, world):
        pk = self.ask(world.awa_api).data["id"]
        assert world.binta_api.post(f"/api/v1/forum/{pk}/reply/", {"body": "Moi aussi"}).status_code == 201
        assert world.other_api.get("/api/v1/forum/", {"scope": "school"}).data["count"] == 1

    def test_who_moderates(self, world):
        pk = self.ask(world.awa_api, world.course, pinned=True).data["id"]
        url = f"/api/v1/forum/{pk}/"
        assert Topic.objects.get(pk=pk).pinned is False  # a student does not pin
        assert world.awa_api.patch(url, {"closed": True}).status_code == 403
        assert world.teacher_api.patch(url, {"title": "Autre"}).status_code == 403  # not their words
        assert world.teacher_api.patch(url, {"pinned": True, "closed": True}).data["closed"] is True
        assert world.awa_api.post(f"{url}reply/", {"body": "encore"}).status_code == 400
        # The school's forum is run by whoever sees every class, not by any teacher.
        school_topic = self.ask(world.binta_api).data["id"]
        assert world.teacher_api.delete(f"/api/v1/forum/{school_topic}/").status_code == 403
        assert world.director_api.delete(f"/api/v1/forum/{school_topic}/").status_code == 204

    def test_removing_a_reply(self, world):
        pk = self.ask(world.awa_api).data["id"]
        reply = world.binta_api.post(f"/api/v1/forum/{pk}/reply/", {"body": "oups"}).data["replies"][0]["id"]
        url = f"/api/v1/forum/{pk}/replies/{reply}/"
        assert world.awa_api.delete(url).status_code == 403
        assert world.binta_api.delete(url).data["replies"] == []

    def test_an_author_deletes_a_question_nobody_answered(self, world):
        pk = self.ask(world.awa_api).data["id"]
        world.binta_api.post(f"/api/v1/forum/{pk}/reply/", {"body": "x"})
        assert world.awa_api.delete(f"/api/v1/forum/{pk}/").status_code == 403
        other = self.ask(world.awa_api).data["id"]
        assert world.awa_api.delete(f"/api/v1/forum/{other}/").status_code == 204


class TestAgenda:
    def test_the_students_calendar(self, school, level, world):
        from apps.academics.models import Level
        from apps.administration.models import CalendarEvent

        today = timezone.localdate()
        elsewhere = Level.objects.create(school=school, name="10ème année", order=10)

        def event(title, kind="event", levels=()):
            e = CalendarEvent.objects.create(
                school=school, title=title, kind=kind, start_date=today, end_date=today
            )
            e.levels.set(levels)

        event("Fête de l'école")
        event("Composition", "exam", [level])
        event("Brevet", "exam", [elsewhere])
        event("Conseil des professeurs", "meeting")
        set_homework(world.teacher_api, world.course)
        set_homework(world.other_api, world.other_course, title="Autre classe")
        window = {"date_from": today, "date_to": today + timedelta(days=7)}
        titles = {i["title"] for i in world.awa_api.get("/api/v1/agenda/", window).data}
        assert titles == {"Fête de l'école", "Composition", "Exercices 4 à 7"}
        # The teacher sees the meeting and their own homework.
        titles = {i["title"] for i in world.teacher_api.get("/api/v1/agenda/", window).data}
        assert {"Conseil des professeurs", "Exercices 4 à 7"} <= titles
        assert "Autre classe" not in titles

    def test_the_range_is_limited(self, world):
        window = {"date_from": "2026-01-01", "date_to": "2027-01-01"}
        assert world.awa_api.get("/api/v1/agenda/", window).status_code == 400


def test_other_schools_homework_does_not_exist(world, other_school, make_member, client_for):
    pk = set_homework(world.teacher_api, world.course).data["id"]
    outsider = client_for(make_member(other_school, "director"), other_school)
    assert outsider.get(f"/api/v1/homework/{pk}/").status_code == 404
    assert set_homework(outsider, world.course).status_code == 400
    assert Homework.objects.count() == 1
