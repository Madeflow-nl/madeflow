from __future__ import annotations

from django.urls import URLPattern, URLResolver, path

from announcements import views

app_name = "announcements"
urlpatterns: list[URLPattern | URLResolver] = [
    path("nieuw/", views.mededelingen_create_view, name="create"),
    path("<int:pk>/bewerken/", views.mededelingen_edit_view, name="edit"),
]
