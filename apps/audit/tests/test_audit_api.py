import pytest

from apps.audit import serializers, services
from apps.audit.models import AuditLog
from apps.audit.places import Place
from conftest import PASSWORD

pytestmark = pytest.mark.django_db
URL = "/api/v1/audit-logs/"
ANDROID = "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 Chrome/143.0.0.0 Mobile Safari/537.36"


@pytest.fixture
def conakry(monkeypatch):
    def locate(address):
        return Place("Conakry", "GN") if address == "41.223.48.10" else Place()

    monkeypatch.setattr(services, "locate", locate)
    monkeypatch.setattr(serializers, "locate", locate)


def test_a_sign_in_says_which_device_and_where(school, make_member, client_for, client, conakry):
    director = make_member(school, "director")
    answer = client.post(
        "/api/v1/auth/login/",
        {"login": director.email, "password": PASSWORD},
        content_type="application/json",
        HTTP_USER_AGENT=ANDROID,
        HTTP_X_DEVICE="platform=Android&version=14&model=SM-A145F",
        REMOTE_ADDR="41.223.48.10",
    )
    assert answer.status_code == 200
    entry = AuditLog.objects.get(action="login")
    assert (entry.device, entry.city, entry.country) == (
        "Samsung SM-A145F · Android 14 · Chrome",
        "Conakry",
        "GN",
    )
    api = client_for(director, school)
    row = next(r for r in api.get(URL).data["results"] if r["id"] == entry.pk)
    assert (row["device"], row["city"], row["country"]) == (entry.device, "Conakry", "GN")
    assert [r["id"] for r in api.get(URL, {"search": "A145F"}).data["results"]] == [entry.pk]
    assert [r["id"] for r in api.get(URL, {"search": "conakry"}).data["results"]] == [entry.pk]


def test_older_entries_are_filled_in_when_read(school, make_member, client_for, conakry):
    old = AuditLog.objects.create(school=school, action="update", ip="41.223.48.10", user_agent=ANDROID)
    api = client_for(make_member(school, "director"), school)
    row = api.get(f"{URL}{old.pk}/").data
    assert (row["device"], row["city"], row["country"]) == ("Android · Chrome", "Conakry", "GN")
    assert AuditLog.objects.get(pk=old.pk).device == ""


def test_the_site_may_send_the_device(client, settings):
    answer = client.options(
        "/api/v1/auth/login/",
        HTTP_ORIGIN=settings.CORS_ALLOWED_ORIGINS[0],
        HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
        HTTP_ACCESS_CONTROL_REQUEST_HEADERS="x-device",
    )
    assert "x-device" in answer["access-control-allow-headers"]
