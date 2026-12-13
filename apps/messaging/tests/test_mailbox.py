"""The mailbox as an email client: folders, flags, search, copies, forwards and drafts."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.messaging.models import MessageDraft, MessageRecipient
from apps.people.models import StaffMember

from .test_messaging import URL, act, send, world  # noqa: F401

pytestmark = pytest.mark.django_db
DRAFTS = f"{URL}drafts/"


def box(api, name, **params):
    return [m["id"] for m in api.get(URL, {"box": name, **params}).data["results"]]


def user(u):
    return {"kind": "user", "id": u.pk}


class TestFolders:
    def test_delete_restore_and_delete_for_good(self, world):  # noqa: F811
        teacher, awa = world.api(world.teacher), world.api(world.awa)
        pk = send(teacher, user(world.awa)).data["id"]
        assert act(awa, "purge", pk).status_code == 204
        assert box(awa, "inbox") == [pk]  # never straight from the inbox

        act(awa, "delete", pk)
        assert (box(awa, "inbox"), box(awa, "deleted"), box(awa, "all")) == ([], [pk], [])
        assert awa.get(f"{URL}{pk}/").data["messages"][0]["folder"] == "deleted"
        act(awa, "restore", pk)
        assert box(awa, "inbox") == [pk]

        act(awa, "delete", pk)
        assert awa.post(f"{URL}empty-deleted/").status_code == 204
        assert box(awa, "deleted") == []
        assert awa.get(f"{URL}{pk}/").status_code == 404
        # The sender's copy never moved.
        assert box(teacher, "sent") == [pk]
        act(teacher, "delete", pk)
        assert (box(teacher, "sent"), box(teacher, "deleted")) == ([], [pk])
        act(teacher, "purge", pk)
        assert teacher.get(f"{URL}{pk}/").status_code == 404

    def test_archive_flag_and_unread(self, world):  # noqa: F811
        awa = world.api(world.awa)
        pk = send(world.api(world.teacher), user(world.awa)).data["id"]
        assert awa.get(f"{URL}folders/").data == {"unread": 1, "drafts": 0}
        act(awa, "archive", pk)
        assert (box(awa, "inbox"), box(awa, "archive")) == ([], [pk])
        assert awa.get(f"{URL}unread-count/").data == {"unread": 0}
        act(awa, "inbox", pk)
        act(awa, "flag", pk)
        assert (box(awa, "inbox"), box(awa, "flagged")) == ([pk], [pk])
        act(awa, "read", pk)
        assert box(awa, "inbox", show="unread") == []
        act(awa, "unread", pk)
        assert box(awa, "inbox", show="unread") == [pk]
        assert box(awa, "inbox", show="files") == []

    @pytest.mark.parametrize("action", ["read", "flag", "archive", "delete", "purge"])
    def test_one_never_sorts_someone_elses_mailbox(self, world, action):  # noqa: F811
        pk = send(world.api(world.teacher), user(world.awa)).data["id"]
        before = list(MessageRecipient.objects.values())
        for other in (world.director, world.aicha, world.other_teacher):
            assert act(world.api(other), action, pk).status_code == 204
        assert list(MessageRecipient.objects.values()) == before
        assert box(world.api(world.teacher), "sent") == [pk]

    def test_search(self, world):  # noqa: F811
        teacher, awa = world.api(world.teacher), world.api(world.awa)
        trip = send(teacher, user(world.awa), subject="Sortie au musée").data["id"]
        send(teacher, user(world.aicha), subject="Bulletin", body="À signer")
        assert box(teacher, "sent", search="musée sortie") == [trip]
        assert box(teacher, "all", search="Awa") == [trip]  # whom one wrote to
        assert box(awa, "inbox", search="musée") == [trip]
        # Who else received it is not something a search may reveal.
        both = send(teacher, user(world.awa), user(world.aicha)).data["id"]
        assert both not in box(awa, "inbox", search="Aïcha")


class TestWriting:
    def test_copies(self, world):  # noqa: F811
        sent = send(world.api(world.director), user(world.teacher), cc=[user(world.accountant)])
        message = sent.data["messages"][0]
        assert message["cc"][0]["id"] == world.accountant.pk
        assert message["recipients_count"] == 2
        assert box(world.api(world.accountant), "inbox") == [message["id"]]
        refused = send(world.api(world.awa), user(world.teacher), cc=[user(world.binta)])
        assert refused.status_code == 400

    def test_reply_all(self, world):  # noqa: F811
        w = world
        pk = send(w.api(w.director), user(w.teacher), user(w.accountant), cc=[user(w.other_teacher)]).data[
            "id"
        ]
        everyone = w.api(w.teacher).get(f"{URL}{pk}/reply-all/").data
        assert [p["id"] for p in everyone["to"]] == [w.director.pk, w.accountant.pk]
        assert [p["id"] for p in everyone["cc"]] == [w.other_teacher.pk]
        answer = send(w.api(w.teacher), *everyone["to"], cc=everyone["cc"], reply_to=pk)
        assert answer.status_code == 201
        assert len(answer.data["messages"]) == 2

    def test_a_student_reaches_nobody_new_by_replying_to_all(self, world):  # noqa: F811
        w, awa = world, world.api(world.awa)
        pk = send(w.api(w.other_teacher), {"kind": "students"}).data["id"]
        assert [p["id"] for p in awa.get(f"{URL}{pk}/reply-all/").data["to"]] == [w.other_teacher.pk]
        assert send(awa, user(w.other_teacher), reply_to=pk).status_code == 201
        assert send(awa, user(w.other_teacher), user(w.binta), reply_to=pk).status_code == 400
        assert send(awa, {"kind": "students"}, reply_to=pk).status_code == 400

    def test_staff_answer_a_group_they_cannot_name(self, world, make_course):  # noqa: F811
        w = world
        make_course(w.a, "Anglais", teacher=StaffMember.objects.get(user=w.other_teacher))
        pk = send(w.api(w.awa), {"kind": "my_teachers"}).data["id"]
        to = w.api(w.teacher).get(f"{URL}{pk}/reply-all/").data["to"]
        assert {p["id"] for p in to} == {w.awa.pk, w.other_teacher.pk}

    def test_a_forward_takes_the_file_along(self, world):  # noqa: F811
        w = world
        file = SimpleUploadedFile("programme.pdf", b"%PDF-1.4", content_type="application/pdf")
        to = f'[{{"kind": "user", "id": {w.teacher.pk}}}]'
        data = {"to": to, "subject": "Programme", "body": "Ci-joint.", "file": file}
        pk = w.api(w.director).post(URL, data, format="multipart").data["id"]
        forwarded = send(w.api(w.teacher), user(w.awa), forward_of=pk).data["id"]
        assert w.api(w.awa).get(f"{URL}{forwarded}/file/").status_code == 200
        assert w.api(w.awa).get(f"{URL}{pk}/").status_code == 404
        # Nobody forwards what they never had.
        assert send(w.api(w.accountant), user(w.awa), forward_of=pk).status_code == 400


class TestDrafts:
    def test_kept_changed_and_gone_once_sent(self, world):  # noqa: F811
        api = world.api(world.teacher)
        chosen = [{**user(world.awa), "label": "Awa Diallo"}]
        made = api.post(DRAFTS, {"subject": "Sor", "to": chosen}, format="json")
        assert made.status_code == 201
        pk = made.data["id"]
        assert api.patch(f"{DRAFTS}{pk}/", {"subject": "Sortie"}, format="json").status_code == 200
        [kept] = api.get(DRAFTS).data["results"]
        assert (kept["subject"], kept["to"][0]["label"]) == ("Sortie", "Awa Diallo")
        assert api.get(f"{URL}folders/").data["drafts"] == 1
        send(api, user(world.awa), draft=pk)
        assert not MessageDraft.objects.exists()

    def test_nobody_elses(self, world, other_school, client_for):  # noqa: F811
        pk = world.api(world.teacher).post(DRAFTS, {"subject": "Privé"}, format="json").data["id"]
        for other in (world.director, world.awa):
            api = world.api(other)
            assert api.get(DRAFTS).data["count"] == 0
            assert api.patch(f"{DRAFTS}{pk}/", {"subject": "x"}, format="json").status_code == 404
            assert api.delete(f"{DRAFTS}{pk}/").status_code == 404
            send(api, user(world.teacher), draft=pk)
        assert MessageDraft.objects.filter(pk=pk).exists()

    def test_a_draft_gives_no_right_to_write(self, world):  # noqa: F811
        awa = world.api(world.awa)
        chosen = [{**user(world.binta), "label": "Binta"}]
        assert awa.post(DRAFTS, {"to": chosen}, format="json").status_code == 201
        assert send(awa, *chosen).status_code == 400
        hidden = send(world.api(world.teacher), user(world.aicha)).data["id"]
        assert awa.post(DRAFTS, {"origin": hidden}, format="json").status_code == 400
