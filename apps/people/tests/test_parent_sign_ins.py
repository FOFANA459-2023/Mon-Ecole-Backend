"""Parents' sign-in: given next to their child, closed to everything but their children."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts.models import Membership, Role
from apps.accounts.services import add_member, update_member
from apps.administration.models import Announcement
from apps.audit.models import AuditLog
from apps.messaging.services import _members
from apps.notifications.events import announcement_recipients
from apps.people.models import Guardian
from apps.people.services import give_guardian_login, link_guardian, unlink_guardian
from conftest import PASSWORD

pytestmark = pytest.mark.django_db


@pytest.fixture
def office(school, make_member, client_for):
    return client_for(make_member(school, "admin_staff"), school)


@pytest.fixture
def make_parent(school, make_student):
    """A parent linked to a student: returns the link."""

    def _make(student=None, first_name="Fatou", last_name="Diallo", **data):
        return link_guardian(
            student or make_student(),
            guardian_data={"first_name": first_name, "last_name": last_name, "phone": "620000000", **data},
            relationship="mother",
        )

    return _make


def url(link):
    return f"/api/v1/students/{link.student_id}/guardians/{link.pk}/login/"


def sign_in(client, login, password):
    return client.post(
        "/api/v1/auth/login/", {"login": login, "password": password}, content_type="application/json"
    )


def member(user, school):
    return Membership.objects.get(user=user, school=school)


def test_the_school_hands_over_a_username_and_a_password(school, office, make_parent, client):
    link = make_parent()
    answer = office.post(url(link))
    assert answer.status_code == 200
    assert answer.data["username"] == "fatou.diallo"
    assert answer.data["existing_account"] is False
    link.guardian.refresh_from_db()
    membership = member(link.guardian.user, school)
    assert membership.is_parent_only
    assert membership.permission_codes() == frozenset()
    assert link.guardian.user.invitation_expires_at > timezone.now() + timedelta(days=29)
    signed_in = sign_in(client, "fatou.diallo", answer.data["temporary_password"])
    assert signed_in.status_code == 200
    assert signed_in.json()["user"]["must_change_password"] is True
    shown = office.get(f"/api/v1/students/{link.student_id}/").data["guardians"][0]["login"]
    assert shown["username"] == "fatou.diallo"
    assert shown["is_active"] is True
    assert AuditLog.objects.filter(summary__contains="Parent sign-in created: Fatou Diallo").exists()


def test_only_for_those_who_give_sign_ins(school, make_parent, make_member, client_for):
    link = make_parent()
    for role in ("teacher", "accountant", "it_staff"):
        api = client_for(make_member(school, role), school)
        assert api.post(url(link)).status_code == 403
    accountant = client_for(Membership.objects.get(roles__key="accountant", school=school).user, school)
    assert accountant.get(f"/api/v1/students/{link.student_id}/").data["guardians"][0]["login"] is None


def test_the_link_must_be_the_students(school, office, make_parent, make_student):
    link = make_parent()
    other = make_student("Binta", "Bah")
    assert office.post(f"/api/v1/students/{other.pk}/guardians/{link.pk}/login/").status_code == 404


def test_a_new_password_replaces_the_old_one(school, office, make_parent, client):
    link = make_parent()
    first = office.post(url(link)).data["temporary_password"]
    second = office.post(url(link)).data
    assert second["username"] == "fatou.diallo"
    assert sign_in(client, "fatou.diallo", first).status_code == 401
    assert sign_in(client, "fatou.diallo", second["temporary_password"]).status_code == 200


def test_suspended_then_given_back(school, office, make_parent):
    link = make_parent()
    assert office.delete(url(link)).status_code == 400
    office.post(url(link))
    link.guardian.refresh_from_db()
    answer = office.delete(url(link))
    assert answer.status_code == 200
    assert answer.data["login"]["is_active"] is False
    assert not member(link.guardian.user, school).is_active
    assert office.post(url(link)).status_code == 200
    assert member(link.guardian.user, school).is_active


def test_unlinking_the_last_child_stops_the_sign_in(school, make_parent, make_student):
    link = make_parent()
    sister = link_guardian(make_student("Binta", "Diallo"), guardian=link.guardian, relationship="mother")
    give_guardian_login(link.guardian)
    user = link.guardian.user
    unlink_guardian(link)
    assert member(user, school).is_active
    unlink_guardian(sister)
    assert not member(user, school).is_active


class TestAParentWhoWorksHere:
    """One account: the staff one. The parent's side never touches its password or its rights."""

    @pytest.fixture
    def teacher(self, school, make_member):
        return make_member(school, "teacher", email="mariama@test.local")

    @pytest.fixture
    def link(self, teacher, make_parent):
        return make_parent(first_name="Mariama", email="Mariama@test.local")

    def test_keeps_their_account_and_password(self, school, office, teacher, link, client):
        answer = office.post(url(link))
        assert answer.data["existing_account"] is True
        assert answer.data["username"] == "mariama@test.local"
        assert answer.data["temporary_password"] == ""
        link.guardian.refresh_from_db()
        assert link.guardian.user == teacher
        membership = member(teacher, school)
        assert membership.is_parent and not membership.is_parent_only
        assert "attendance.record" in membership.permission_codes()
        assert sign_in(client, "mariama@test.local", PASSWORD).status_code == 200

    def test_their_password_cannot_be_reset_from_the_child(self, office, teacher, link):
        office.post(url(link))
        assert office.post(url(link)).status_code == 400
        teacher.refresh_from_db()
        assert teacher.check_password(PASSWORD)

    def test_suspending_the_parent_side_leaves_the_job(self, school, office, teacher, link):
        office.post(url(link))
        assert office.delete(url(link)).status_code == 200
        membership = member(teacher, school)
        assert membership.is_active and not membership.is_parent
        assert "attendance.record" in membership.permission_codes()

    def test_a_suspended_colleague_is_not_brought_back(self, school, office, teacher, link):
        office.post(url(link))
        Membership.objects.filter(user=teacher).update(is_active=False)
        assert office.post(url(link)).status_code == 400
        assert not member(teacher, school).is_active

    def test_changing_their_job_keeps_their_children(self, school, teacher, link):
        give_guardian_login(link.guardian)
        accountant = Role.objects.get(school=school, key="accountant")
        update_member(member(teacher, school), roles=[accountant])
        assert {r.key for r in member(teacher, school).roles.all()} == {"accountant", "parent"}

    def test_still_gets_the_staff_mail_and_news(self, school, teacher, link):
        give_guardian_login(link.guardian)
        assert _members(school).filter(user=teacher).exists()
        news = Announcement.objects.create(school=school, title="Réunion", body="…")
        assert teacher in announcement_recipients(news)


def test_the_role_is_not_given_from_the_users_page(school, make_member):
    parent = Role.objects.get(school=school, key="parent")
    with pytest.raises(Exception, match="student's page"):
        add_member(school, email="x@test.local", roles=[parent], first_name="X", last_name="Y")
    with pytest.raises(Exception, match="student's page"):
        update_member(member(make_member(school, "teacher"), school), roles=[parent])


def test_a_parent_is_refused_everywhere_else(school, office, make_parent, client_for):
    link = make_parent()
    # Even if the school ticks permissions on the built-in role.
    Role.objects.filter(school=school, key="parent").update(permissions=["students.view", "finance.view"])
    give_guardian_login(link.guardian)
    api = client_for(link.guardian.user, school)
    for path in (
        "students/",
        f"students/{link.student_id}/",
        "guardians/",
        "departments/",
        "classes/",
        "courses/",
        "messages/",
        "invoices/",
        "users/",
        "audit-logs/",
        "sign-ins/",
    ):
        assert api.get(f"/api/v1/{path}").status_code == 403, path
    assert api.get("/api/v1/notifications/").status_code == 200


def test_news_for_parents_only_when_the_school_says_so(school, make_parent, client_for):
    link = make_parent()
    give_guardian_login(link.guardian)
    user = link.guardian.user
    Announcement.objects.create(school=school, title="Réunion du personnel", body="…")
    holiday = Announcement.objects.create(school=school, title="Congés", body="…", for_parents=True)
    rows = client_for(user, school).get("/api/v1/announcements/").data["results"]
    assert [r["title"] for r in rows] == ["Congés"]
    assert user in announcement_recipients(holiday)
    assert user not in announcement_recipients(Announcement.objects.get(title="Réunion du personnel"))
    assert not _members(school).filter(user=user).exists()


def test_the_sign_in_desk_lists_parents_apart(school, make_parent, make_member, client_for):
    link = make_parent()
    give_guardian_login(link.guardian)
    desk = client_for(make_member(school, "it_staff"), school)

    def logins(who):
        return {r["login"] for r in desk.get("/api/v1/sign-ins/", {"who": who}).data["results"]}

    assert logins("parents") == {"fatou.diallo"}
    assert "fatou.diallo" not in logins("staff") | logins("students")
    pk = member(link.guardian.user, school).pk
    assert desk.post(f"/api/v1/sign-ins/{pk}/new-password/").status_code == 200
    link.guardian.user.refresh_from_db()
    assert link.guardian.user.invitation_expires_at > timezone.now() + timedelta(days=29)
    director = client_for(make_member(school, "director"), school)
    assert "fatou.diallo" not in str(director.get("/api/v1/users/").data)


def test_the_account_follows_the_name_on_the_record(school, office, make_parent, client_for):
    link = make_parent()
    office.post(url(link))
    path = f"/api/v1/students/{link.student_id}/guardians/{link.pk}/"
    office.patch(path, {"last_name": "Camara"}, format="json")
    user = Guardian.objects.get(pk=link.guardian_id).user
    assert user.last_name == "Camara"
    # The school's record decides, not the parent.
    me = client_for(user, school).patch("/api/v1/me/", {"last_name": "Autre", "phone": "621"}, format="json")
    assert (me.data["last_name"], me.data["phone"]) == ("Camara", "621")
