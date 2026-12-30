"""Backoffice-routes voor de kassatelling (host: de gewone backoffice).

`kassa/urls.py` is uitsluitend de urlconf van het kassa-subdomein en wordt nergens
via `include()` in `bakery_backoffice/urls.py` opgenomen; een backoffice-route kan
daar dus niet op meeliften. Vandaar een eigen urlconf, naar het patroon van
`sourcing/urls.py`.
"""

from __future__ import annotations

from django.urls import path

from kassa import views_kastelling_backoffice as views

app_name = "kastelling"

urlpatterns = [
    path("", views.kastelling, name="tellen"),
    path("eerdere/", views.kastelling_lijst, name="lijst"),
    path("<int:telling_id>/", views.kastelling_detail, name="detail"),
    path("<int:telling_id>/pdf/", views.kastelling_pdf, name="pdf"),
]
