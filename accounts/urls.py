from __future__ import annotations

from django.urls import path

from accounts import views

app_name = "accounts"

urlpatterns = [
    path("", views.account_list, name="list"),
    path("<int:pk>/bewerken/", views.account_edit, name="edit"),
    path("<int:pk>/wachtwoord-link/", views.account_send_password_link, name="send_password_link"),
    path("<int:pk>/toggle/", views.account_toggle, name="toggle"),
    path("api/list/", views.account_list_api, name="account_list_api"),
    path("api/<int:pk>/detail/", views.account_detail_api, name="account_detail_api"),
]
