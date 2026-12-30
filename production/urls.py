"""
Production URL configuration.
"""

from django.urls import path

from . import views, views_qv, views_winkel
from .views import dag_api_view

app_name = "production"

urlpatterns = [
    path("api/dag/<str:date_str>/", dag_api_view, name="production_dag_api"),
    path(
        "api/dag/<str:date_str>/product/<int:pk>/bestellers/",
        views_qv.bestellers_view,
        name="bestellers",
    ),
    path("", views.production_matrix, name="matrix"),
    path("winkelvoorraad/", views_winkel.winkelvoorraad, name="winkelvoorraad"),
    path(
        "winkelvoorraad/correctie/",
        views_winkel.winkelvoorraad_correctie,
        name="winkelvoorraad_correctie",
    ),
    path("stock/save/", views.save_stock_production, name="save_stock"),
    path("voorraad/correctie/", views.save_voorraad_correctie, name="save_voorraad_correctie"),
    path("copy-stock/", views_qv.copy_stock_production_view, name="copy_stock"),
    path("recent-stock-dates/", views_qv.recent_stock_dates, name="recent_stock_dates"),
    path("productielijst/pdf/", views.productielijst_pdf, name="productielijst_pdf"),
    path(
        "bestellingenoverzicht/pdf/",
        views.bestellingenoverzicht_pdf,
        name="bestellingenoverzicht_pdf",
    ),
    path(
        "bereidingsoverzicht/pdf/",
        views.bereidingsoverzicht_pdf,
        name="bereidingsoverzicht_pdf",
    ),
]
