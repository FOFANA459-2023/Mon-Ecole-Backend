import pytest
from django.utils import timezone

from apps.accounts.models import Membership, Role, User
from apps.people.services import archive_student, give_student_login, restore_student, update_student
from apps.schools.services import erase_school
from conftest import PASSWORD

pytestmark = pytest.mark.django_db


@pytest.fixture
def director(school, make_member, client_for):
    return client_for(make_member(school, "director"), school)


def test_the_school_creates_a_login_the_student_can_use(school, director, make_student, client):
    student = make_student("Aïssatou Lamarana", "Baldé")
    created = director.post(f"/api/v1/students/{student.pk}/login/")
    assert created.status_code == 200
    assert created.data["username"] == "aissatou.balde"

    signed_in = client.post(
        "/api/v1/auth/login/",
        {"login": created.data["username"], "password": created.data["temporary_password"]},
        content_type="application/json",
    )
    assert signed_in.status_code == 200
    me = signed_in.json()["user"]
    assert me["must_change_password"] is True
    assert me["email"] == ""  # the placeholder address is never shown
    assert [r["key"] for r in me["memberships"][0]["roles"]] == ["student"]

    detail = director.get(f"/api/v1/students/{student.pk}/").data["login"]
    assert detail["username"] == "aissatou.balde"
    assert detail["is_active"] is True


def test_usernames_do_not_collide(make_student):
    names = [give_student_login(make_student("Awa", "Diallo"))[0] for _ in range(3)]
    assert names == ["awa.diallo", "awa.diallo2", "awa.diallo3"]


def test_asking_again_gives_a_new_password_to_the_same_account(make_student):
    student = make_student()
    username, first = give_student_login(student)
    user = student.user
    assert give_student_login(student) != (username, first)
    user.refresh_from_db()
    assert student.user_id == user.pk
    assert not user.check_password(first)


def test_suspending_and_giving_back(school, director, make_student):
    student = make_student()
    give_student_login(student)
    suspended = director.delete(f"/api/v1/students/{student.pk}/login/")
    assert suspended.data["login"]["is_active"] is False
    director.post(f"/api/v1/students/{student.pk}/login/")
    assert Membership.objects.get(user=student.user, school=school).is_active


def test_archiving_ends_the_access(school, make_student):
    student = make_student()
    give_student_login(student)
    archive_student(student)
    assert not Membership.objects.get(user=student.user, school=school).is_active
    restore_student(student)
    assert Membership.objects.get(user=student.user, school=school).is_active


def test_a_whole_class_a_few_at_a_time(director, make_class, make_pupil, monkeypatch):
    monkeypatch.setattr("apps.people.services.LOGINS_PER_CALL", 2)
    class_group = make_class()
    for n in range(3):
        make_pupil(class_group, f"Awa{n}", login=False)
    make_pupil(class_group, "Déjà")  # already has one: not touched
    first = director.post("/api/v1/students/class-logins/", {"class_group": class_group.pk}).data
    assert (len(first["logins"]), first["remaining"]) == (2, 1)
    second = director.post("/api/v1/students/class-logins/", {"class_group": class_group.pk}).data
    assert (len(second["logins"]), second["remaining"]) == (1, 0)


def test_teachers_do_not_hand_out_logins(school, make_member, client_for, make_student):
    teacher = client_for(make_member(school, "teacher"), school)
    assert teacher.post(f"/api/v1/students/{make_student().pk}/login/").status_code == 403


def test_students_stay_out_of_the_users_page(school, director, make_student, make_member):
    student = make_student()
    give_student_login(student)
    member = Membership.objects.get(user=student.user)
    listed = {m["id"] for m in director.get("/api/v1/users/").data["results"]}
    assert member.pk not in listed
    assert (
        director.post(f"/api/v1/users/{member.pk}/reset-password/", {"new_password": PASSWORD}).status_code
        == 404
    )
    # Nor can staff be made students from there.
    teacher = Membership.objects.get(user=make_member(school, "teacher"))
    role = Role.objects.get(school=school, key="student")
    refused = director.patch(f"/api/v1/users/{teacher.pk}/", {"role_ids": [role.pk]}, format="json")
    assert refused.status_code == 400


def test_a_student_cannot_change_their_name(school, make_student, client_for):
    student = make_student("Awa", "Diallo")
    give_student_login(student)
    client = client_for(student.user, school)
    client.patch("/api/v1/me/", {"first_name": "Le Directeur", "phone": "620000000"}, format="json")
    student.user.refresh_from_db()
    assert (student.user.first_name, student.user.phone) == ("Awa", "620000000")
    update_student(student, data={"first_name": "Hawa"})
    student.user.refresh_from_db()
    assert student.user.first_name == "Hawa"


def test_no_email_is_ever_sent_to_a_student(school, make_student):
    from apps.notifications.models import Kind, NotificationPreference, OutboundEmail
    from apps.notifications.services import notify

    student = make_student()
    give_student_login(student)
    NotificationPreference.objects.create(user=student.user, kind=Kind.HOMEWORK, in_app=True, email=True)
    params = {"subject": "Maths", "title": "Ex. 4", "date": "01/10/2026"}
    assert notify(school, [student.user], Kind.HOMEWORK, message="homework_new", params=params) == 1
    assert not OutboundEmail.objects.exists()


def test_announcements_reach_students_only_when_asked(school, make_member, make_student, client_for):
    from apps.administration.models import Announcement
    from apps.notifications.events import announcement_recipients

    student = make_student()
    give_student_login(student)
    teacher = make_member(school, "teacher")
    staff_only = Announcement.objects.create(
        school=school, title="Réunion", body="…", publish_at=timezone.now()
    )
    for_all = Announcement.objects.create(
        school=school, title="Fête", body="…", publish_at=timezone.now(), for_students=True
    )
    titles = [
        a["title"] for a in client_for(student.user, school).get("/api/v1/announcements/").data["results"]
    ]
    assert titles == ["Fête"]
    assert announcement_recipients(staff_only) == [teacher]
    assert set(announcement_recipients(for_all)) == {teacher, student.user}


def test_deleting_a_school_deletes_its_students_accounts(school, make_student, make_member):
    student = make_student()
    give_student_login(student)
    teacher = make_member(school, "teacher")
    erase_school(school)
    assert not User.objects.filter(pk=student.user_id).exists()
    assert User.objects.filter(pk=teacher.pk).exists()
