"""Logos and photos on printed documents: people upload whatever their phone gives them."""

import pytest
from django.core.files.base import ContentFile

from apps.enrollments.pdf import enrollment_form_pdf
from apps.enrollments.services import enroll
from apps.people.pdf import student_cards_pdf
from conftest import picture


@pytest.mark.django_db
class TestPrintedImages:
    def test_a_large_logo_and_photo_do_not_make_a_heavy_card(self, school, make_student, make_class):
        school.logo.save("big.png", ContentFile(picture(1300, 1300)))
        student = make_student()
        student.photo.save("photo.jpg", ContentFile(picture(1600, 2000, mode="RGB", kind="JPEG")))
        enroll(student, make_class())
        assert len(student_cards_pdf(school, [student])) < 200_000

    def test_the_enrolment_form_shows_the_photo(self, school, make_student, make_class):
        student = make_student()
        student.photo.save("photo.jpg", ContentFile(picture(300, 400, mode="RGB", kind="JPEG")))
        content = enrollment_form_pdf(enroll(student, make_class()))
        assert content.count(b"/Subtype /Image") >= 2  # the logo and the photo

    @pytest.mark.parametrize(
        ("mode", "kind"), [("CMYK", "JPEG"), ("P", "PNG"), ("L", "PNG"), ("RGB", "WEBP")]
    )
    def test_every_kind_of_picture_prints(self, school, make_student, make_class, mode, kind):
        school.logo.save(f"logo.{kind.lower()}", ContentFile(picture(mode=mode, kind=kind)))
        content = enrollment_form_pdf(enroll(make_student(), make_class()))
        assert b"/Subtype /Image" in content

    @pytest.mark.parametrize("name", ["logo.png", "logo.svg"])
    def test_an_unreadable_logo_is_left_out(self, school, make_student, make_class, name):
        school.logo.save(name, ContentFile(b"not a picture"))
        student = make_student()
        assert enrollment_form_pdf(enroll(student, make_class())).startswith(b"%PDF")
        assert student_cards_pdf(school, [student]).startswith(b"%PDF")


@pytest.mark.django_db
def test_the_site_may_read_the_name_of_a_file(client, settings):
    """Without this header the browser hides the name, and every download is called "document.pdf"."""
    origin = settings.CORS_ALLOWED_ORIGINS[0]
    response = client.get("/api/v1/me/", HTTP_ORIGIN=origin)
    assert "content-disposition" in response["Access-Control-Expose-Headers"].lower()
