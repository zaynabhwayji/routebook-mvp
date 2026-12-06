from django.urls import path

from operations import views

urlpatterns = [
    path("", views.home, name="home"),
    path("days/new/", views.day_new, name="day_new"),
    path("days/<uuid:day_id>/", views.day_detail, name="day_detail"),
    path("days/<uuid:day_id>/load/", views.day_load, name="day_load"),
]
