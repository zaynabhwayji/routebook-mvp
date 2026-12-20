from django.urls import path

from operations import views

# Routes follow TDD §5.1 (UI-01 to UI-07). Day and sale ids are UUIDs.
urlpatterns = [
    path("", views.home, name="home"),
    path("days/new/", views.day_new, name="day_new"),  # UI-01
    path("days/<uuid:day_id>/", views.day_detail, name="day_detail"),  # UI-03
    path("days/<uuid:day_id>/load/", views.day_load, name="day_load"),  # UI-02
    path("days/<uuid:day_id>/sales/", views.sale_create, name="sale_create"),  # UI-04
    path(
        "days/<uuid:day_id>/sales/<uuid:sale_id>/correct/",
        views.sale_correct_one,
        name="sale_correct_one",
    ),  # UI-05
    path("days/<uuid:day_id>/corrections/", views.sale_correct, name="sale_correct"),
    path("days/<uuid:day_id>/reconcile/", views.day_reconcile, name="day_reconcile"),  # UI-06
    path("days/<uuid:day_id>/audit/", views.day_audit, name="day_audit"),  # UI-07
]
