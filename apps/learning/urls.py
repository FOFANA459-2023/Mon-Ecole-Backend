from django.urls import path
from rest_framework.routers import SimpleRouter

from . import api

router = SimpleRouter()
router.register("courses", api.CourseViewSet, basename="course")
router.register("homework", api.HomeworkViewSet, basename="homework")
router.register("submissions", api.SubmissionViewSet, basename="submission")
router.register("forum", api.TopicViewSet, basename="topic")

urlpatterns = [
    path("agenda/", api.AgendaView.as_view(), name="agenda"),
    path("my-results/", api.MyResultsView.as_view(), name="my-results"),
    *router.urls,
]
