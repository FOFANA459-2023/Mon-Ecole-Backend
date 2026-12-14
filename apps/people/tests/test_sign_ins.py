"""The IT staff of a school: new passwords for everyone but the Director, and nothing else."""

import pytest
from django.utils import timezone

from apps.accounts.models import Membership, Role
from apps.audit.models import AuditLog
from conftest import PASSWORD

pytestmark = pytest.mark.django_db
URL = "/api/v1/sign-ins/"


@pytest.fixture
def it_staff(school, make_member, client_for):
    return client_for(make_member(school, "it_staff"), school)


def member(user, school):
    return Membership.objects.get(user=user, school=school)


def reset(client, user, school):
    return client.post(f"{URL}{member(user, school).pk}/new-password/")


def sign_in(client, login, password):
    return client.post(
        "/api/v1/auth/login/", {"login": login, "password": password}, content_type="application/json"
    )


def test_gives_a_new_password_to_students_teachers_and_staff(
    school, it_staff, make_member, make_class, make_pupil, client
):
    _student, pupil = make_pupil(make_class())
    for user, login in [
        (pupil, pupil.username),
        (make_member(school, "teacher"), "teacher.alpha@test.local"),
        (make_member(school, "accountant"), "accountant.alpha@test.local"),
    ]:
        answer = reset(it_staff, user, school)
        assert answer.status_code == 200
        assert answer.data["login"] == login
        assert sign_in(client, login, PASSWORD).status_code == 401
        signed_in = sign_in(client, login, answer.data["temporary_password"])
        assert signed_in.status_code == 200
        assert signed_in.json()["user"]["must_change_password"] is True
    entry = AuditLog.objects.filter(action="password_reset").latest("id")
    assert entry.user.email == "it_staff.alpha@test.local"


def test_never_the_directors_password(school, it_staff, make_member):
    director = make_member(school, "director")
    refused = reset(it_staff, director, school)
    assert refused.status_code == 400
    director.refresh_from_db()
    assert director.check_password(PASSWORD)
    row = next(r for r in it_staff.get(URL).data["results"] if r["id"] == member(director, school).pk)
    assert row["blocked"] == "director"


def test_nor_of_someone_who_manages_users_nor_their_own(school, it_staff, make_member):
    deputy = make_member(school, "teacher", email="deputy@test.local")
    role = Role.objects.create(school=school, name="Deputy", permissions=["users.manage"])
    member(deputy, school).roles.add(role)
    assert reset(it_staff, deputy, school).status_code == 400
    me = Membership.objects.get(roles__key="it_staff", school=school)
    assert it_staff.post(f"{URL}{me.pk}/new-password/").status_code == 400


def test_a_password_that_opens_another_school_is_out_of_reach(
    school, other_school, it_staff, make_member, client_for, owner
):
    shared = make_member(school, "teacher")
    Membership.objects.create(user=shared, school=other_school).roles.set(
        Role.objects.filter(school=other_school, key="accountant")
    )
    assert reset(it_staff, shared, school).status_code == 400
    director = client_for(make_member(school, "director"), school)
    url = f"/api/v1/users/{member(shared, school).pk}/reset-password/"
    assert director.post(url, {"new_password": PASSWORD}, format="json").status_code == 400
    assert reset(client_for(owner, school), shared, school).status_code == 200


def test_another_school_does_not_exist(other_school, it_staff, make_member):
    stranger = make_member(other_school, "teacher")
    assert reset(it_staff, stranger, other_school).status_code == 404
    assert stranger.full_name not in str(it_staff.get(URL).data)


def test_a_suspended_person_stays_suspended(school, it_staff, make_member):
    teacher = make_member(school, "teacher")
    Membership.objects.filter(user=teacher).update(is_active=False)
    assert reset(it_staff, teacher, school).status_code == 400
    assert not member(teacher, school).is_active


def test_the_list_says_who_can_sign_in(school, it_staff, make_member, make_class, make_pupil):
    _student, pupil = make_pupil(make_class(), "Awa", "Diallo")
    make_member(school, "teacher", email_verified_at=None, must_change_password=True)
    make_member(
        school,
        "accountant",
        must_change_password=True,
        invitation_expires_at=timezone.now() - timezone.timedelta(days=1),
    )
    rows = {r["login"]: r for r in it_staff.get(URL).data["results"]}
    assert rows[pupil.username]["class_name"] == "7ème A"
    assert rows[pupil.username]["status"] == "temporary"
    assert rows["teacher.alpha@test.local"]["status"] == "unconfirmed"
    assert rows["accountant.alpha@test.local"]["status"] == "expired"
    assert rows["it_staff.alpha@test.local"]["blocked"] == "self"
    only = {r["login"] for r in it_staff.get(URL, {"who": "students"}).data["results"]}
    assert only == {pupil.username}
    assert pupil.username not in {r["login"] for r in it_staff.get(URL, {"who": "staff"}).data["results"]}
    found = it_staff.get(URL, {"search": "diallo"}).data["results"]
    assert [r["name"] for r in found] == ["Awa Diallo"]


def test_signs_up_a_whole_class(it_staff, make_class, make_pupil):
    class_group = make_class()
    make_pupil(class_group, "Awa", login=False)
    make_pupil(class_group, "Binta")
    [row] = it_staff.get(f"{URL}classes/").data
    assert (row["name"], row["students"], row["missing"]) == ("7ème A", 2, 1)
    made = it_staff.post(f"{URL}class-logins/", {"class_group": class_group.pk}, format="json").data
    assert [x["full_name"] for x in made["logins"]] == ["Awa Diallo"]
    assert made["remaining"] == 0


@pytest.mark.parametrize(
    "path", ["students/", "staff/", "users/", "roles/", "invoices/", "gradebooks/", "audit-logs/", "courses/"]
)
def test_sees_no_school_record(it_staff, path):
    assert it_staff.get(f"/api/v1/{path}").status_code in {403, 404}


@pytest.mark.parametrize("role", ["teacher", "accountant", "admin_staff"])
def test_only_the_it_staff_and_the_director(role, school, make_member, client_for):
    assert client_for(make_member(school, role), school).get(URL).status_code == 403
    assert client_for(make_member(school, "director"), school).get(URL).status_code == 200


class TestWhatATeacherSees:
    def test_last_login_of_their_own_students_only_and_never_the_username(
        self, school, make_member, make_staff, make_class, make_course, make_pupil, client_for
    ):
        user = make_member(school, "teacher")
        mine, other = make_class("7ème A"), make_class("7ème B")
        make_course(mine, teacher=make_staff(user=user))
        student, account = make_pupil(mine)
        stranger, _account = make_pupil(other, "Binta")
        account.last_login = timezone.now()
        account.save()
        teacher = client_for(user, school)

        [row] = teacher.get("/api/v1/students/").data["results"]
        assert row["activity"]["has_login"] is True
        assert row["activity"]["last_login"] is not None
        detail = teacher.get(f"/api/v1/students/{student.pk}/")
        assert detail.data["login"] is None
        assert account.username not in detail.content.decode()
        assert teacher.get(f"/api/v1/students/{stranger.pk}/").status_code == 404

    def test_the_accountant_sees_neither(self, school, make_member, make_class, make_pupil, client_for):
        student, _user = make_pupil(make_class())
        accountant = client_for(make_member(school, "accountant"), school)
        data = accountant.get(f"/api/v1/students/{student.pk}/").data
        assert (data["activity"], data["login"]) == (None, None)


class TestAClassAtOnce:
    def test_a_namesake_whose_username_was_changed(self, it_staff, make_class, make_pupil):
        """Their old address is still taken: the next one gets a number instead of an error."""
        class_group = make_class()
        _student, first = make_pupil(class_group, "Musu", "Doe")
        first.username = "student"
        first.email = "musu.doe@student.mon-ecole.invalid"
        first.save()
        make_pupil(class_group, "Musu", "Doe", login=False)
        made = it_staff.post(f"{URL}class-logins/", {"class_group": class_group.pk}, format="json")
        assert made.status_code == 200
        assert [x["username"] for x in made.data["logins"]] == ["musu.doe2"]

    def test_all_or_nothing(self, school, it_staff, make_class, make_pupil, monkeypatch):
        """A password nobody was shown is worth nothing: a failure half-way must leave no account behind."""
        from apps.people import services

        class_group = make_class()
        make_pupil(class_group, "Awa", "Abe", login=False)
        make_pupil(class_group, "Binta", "Bah", login=False)
        real = services.new_student_login

        def failing(student, **kwargs):
            if student.last_name == "Bah":
                raise RuntimeError
            return real(student, **kwargs)

        monkeypatch.setattr(services, "new_student_login", failing)
        with pytest.raises(RuntimeError):
            it_staff.post(f"{URL}class-logins/", {"class_group": class_group.pk}, format="json")
        assert not Membership.objects.filter(school=school, roles__key="student").exists()
