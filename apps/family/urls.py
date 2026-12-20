from django.urls import path
from rest_framework.routers import SimpleRouter

from . import api

router = SimpleRouter()
router.register("children", api.ChildViewSet, basename="child")

urlpatterns = [
    path("my-card/", api.MyCardView.as_view(), name="my-card"),
    path("my-card/pdf/", api.MyCardPdfView.as_view(), name="my-card-pdf"),
    *router.urls,
]
