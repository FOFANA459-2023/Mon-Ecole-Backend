import json

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.messaging.models import Message, MessageRecipient

pytestmark = pytest.mark.django_db
URL = "/api/v1/messages/"


@pytest.fixture
def world(school, make_class, make_course, make_staff, make_member, make_pupil, client_for):
    class World:
        pass

    w = World()
    w.a, w.b = make_class("7ème A"), make_class("7ème B")
    w.teacher = make_member(school, "teacher", email="prof.a@test.local")
    w.other_teacher = make_member(school, "teacher", email="prof.b@test.local")
    make_course(w.a, teacher=make_staff("Mamadou", "Barry", user=w.teacher))
    make_course(w.b, teacher=make_staff("Fanta", "Camara", user=w.other_teacher))
    _student, w.awa = make_pupil(w.a, "Awa")
    _student, w.aicha = make_pupil(w.a, "Aïcha", "Bah")
    _student, w.binta = make_pupil(w.b, "Binta")
    w.accountant = make_member(school, "accountant")
    w.director = make_member(school, "director")
    w.parent = make_member(school, "parent")
    w.api = lambda user: client_for(user, school)
    return w


def send(api, *to, **extra):
    data = {"to": list(to), "subject": "Sortie", "body": "Rendez-vous à 8 h.", **extra}
    return api.post(URL, data, format="json")


def received_by(message_id):
    return set(MessageRecipient.objects.filter(message=message_id).values_list("user", flat=True))


def act(api, action, *ids):
    return api.post(f"{URL}actions/", {"ids": list(ids), "action": action}, format="json")


def inbox(api):
    return api.get(URL).data["results"]


class TestGroups:
    def test_staff_write_to_groups(self, world):
        w, api = world, world.api(world.teacher)
        sent = {
            kind: received_by(send(api, {"kind": kind}).data["messages"][0]["id"])
            for kind in ("everyone", "students", "teachers", "staff")
        }
        pupils = {w.awa.pk, w.aicha.pk, w.binta.pk}
        assert sent["students"] == pupils
        assert sent["teachers"] == {w.other_teacher.pk}
        assert sent["staff"] == {w.other_teacher.pk, w.accountant.pk, w.director.pk}
        assert sent["everyone"] == pupils | sent["staff"]  # parents have no portal, the sender no copy

    def test_a_class_and_someone_else_once_each(self, world):
        w = world
        response = send(
            w.api(w.director),
            {"kind": "class", "id": w.a.pk},
            {"kind": "user", "id": w.awa.pk},
            {"kind": "user", "id": w.teacher.pk},
        )
        message = response.data["messages"][0]
        assert received_by(message["id"]) == {w.awa.pk, w.aicha.pk, w.teacher.pk}
        assert message["audiences"][0]["label"] == "7ème A"
        assert message["recipients_count"] == 3

    def test_without_broadcast_staff_write_to_people_only(self, world):
        api = world.api(world.accountant)
        assert api.get(f"{URL}audiences/").data == []
        assert send(api, {"kind": "everyone"}).status_code == 400
        assert send(api, {"kind": "user", "id": world.binta.pk}).status_code == 201


class TestStudents:
    def test_their_teachers_their_class_the_office(self, world):
        w, api = world, world.api(world.awa)
        kinds = {a["kind"]: a["count"] for a in api.get(f"{URL}audiences/").data}
        assert kinds == {"my_teachers": 1, "class": 1, "office": 1}
        sent = send(api, {"kind": "my_teachers"}, {"kind": "class", "id": w.a.pk}, {"kind": "office"})
        assert received_by(sent.data["messages"][0]["id"]) == {w.teacher.pk, w.aicha.pk, w.director.pk}

    @pytest.mark.parametrize("kind", ["everyone", "students", "teachers", "staff"])
    def test_no_mass_mailing(self, world, kind):
        assert send(world.api(world.awa), {"kind": kind}).status_code == 400
        assert not Message.objects.exists()

    def test_not_to_another_class_or_its_teacher(self, world):
        w, api = world, world.api(world.awa)
        assert send(api, {"kind": "class", "id": w.b.pk}).status_code == 400
        assert send(api, {"kind": "user", "id": w.binta.pk}).status_code == 400
        assert send(api, {"kind": "user", "id": w.other_teacher.pk}).status_code == 400
        names = {p["name"] for p in api.get(f"{URL}people/").data}
        assert "Binta Diallo" not in names
        assert "Aïcha Bah" in names

    def test_but_they_may_answer_whoever_wrote(self, world):
        w = world
        first = send(w.api(w.other_teacher), {"kind": "students"}).data["id"]
        answer = send(w.api(w.awa), reply_to=first)
        assert answer.status_code == 201
        assert received_by(answer.data["id"]) == {w.other_teacher.pk}  # not the other students


class TestMailbox:
    def test_read_reply_and_conversation(self, world):
        w = world
        teacher, awa = w.api(w.teacher), w.api(w.awa)
        pk = send(teacher, {"kind": "user", "id": w.awa.pk}).data["id"]
        assert awa.get(f"{URL}unread-count/").data == {"unread": 1}
        assert inbox(awa)[0]["read"] is False
        assert inbox(awa)[0]["recipients_count"] is None  # the sender's business
        awa.get(f"{URL}{pk}/")
        assert awa.get(f"{URL}unread-count/").data == {"unread": 1}  # looking is not marking
        act(awa, "read", pk)
        assert awa.get(f"{URL}unread-count/").data == {"unread": 0}
        assert teacher.get(URL, {"box": "sent"}).data["results"][0]["read_count"] == 1

        thread = send(awa, reply_to=pk, body="Merci !").data["messages"]
        assert [m["body"] for m in thread] == ["Rendez-vous à 8 h.", "Merci !"]
        assert len(teacher.get(f"{URL}{pk}/").data["messages"]) == 2

    def test_nobody_else_reads_it(self, world):
        w = world
        pk = send(w.api(w.teacher), {"kind": "user", "id": w.awa.pk}).data["id"]
        for user in (w.director, w.aicha, w.other_teacher):
            assert w.api(user).get(f"{URL}{pk}/").status_code == 404
            assert send(w.api(user), reply_to=pk).status_code == 400

    def test_deleting_is_only_for_oneself(self, world):
        w = world
        teacher, awa = w.api(w.teacher), w.api(w.awa)
        pk = send(teacher, {"kind": "user", "id": w.awa.pk}).data["id"]
        assert teacher.delete(f"{URL}{pk}/").status_code == 204
        assert teacher.get(URL, {"box": "sent"}).data["count"] == 0
        assert len(inbox(awa)) == 1
        awa.delete(f"{URL}{pk}/")
        assert inbox(awa) == []

    def test_a_file_comes_along(self, world):
        w = world
        file = SimpleUploadedFile("programme.pdf", b"%PDF-1.4", content_type="application/pdf")
        to = json.dumps([{"kind": "user", "id": w.awa.pk}])
        sent = w.api(w.teacher).post(
            URL, {"to": to, "subject": "Programme", "body": "Ci-joint.", "file": file}, format="multipart"
        )
        assert sent.status_code == 201
        pk = sent.data["id"]
        assert w.api(w.awa).get(f"{URL}{pk}/file/")["Content-Disposition"].startswith("attachment")
        assert w.api(w.aicha).get(f"{URL}{pk}/file/").status_code == 404

    def test_someone_who_lost_access_receives_nothing(self, school, world):
        from apps.accounts.models import Membership

        Membership.objects.filter(user=world.awa).update(is_active=False)
        refused = send(world.api(world.teacher), {"kind": "user", "id": world.awa.pk})
        assert refused.status_code == 400


class TestOneSchoolOnly:
    def test_nobody_writes_outside_their_school(self, world, other_school, make_member, client_for):
        stranger = make_member(other_school, "director")
        assert send(world.api(world.director), {"kind": "user", "id": stranger.pk}).status_code == 400
        sent = send(world.api(world.director), {"kind": "everyone"}).data["id"]
        assert stranger.pk not in received_by(sent)
        people = world.api(world.director).get(f"{URL}people/").data
        assert stranger.pk not in {p["id"] for p in people}
        outside = client_for(stranger, other_school)
        assert outside.get(f"{URL}{sent}/").status_code == 404
        assert send(outside, {"kind": "class", "id": world.a.pk}).status_code == 400

    def test_mail_stays_with_its_school(self, world, school, other_school, client_for):
        """Someone who works in two schools has one mailbox in each."""
        from apps.accounts.models import Membership, Role

        both = world.teacher
        membership = Membership.objects.create(user=both, school=other_school)
        membership.roles.set(Role.objects.filter(school=other_school, key="teacher"))
        send(world.api(world.director), {"kind": "user", "id": both.pk})
        assert len(inbox(client_for(both, school))) == 1
        assert inbox(client_for(both, other_school)) == []
        assert client_for(both, other_school).get(f"{URL}unread-count/").data == {"unread": 0}
