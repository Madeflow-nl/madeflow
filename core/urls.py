"""
Core URL configuration.
"""

from django.urls import path
from django.views.generic import RedirectView

from core.views_language import language_preference
from orders.views_settings import ophaalpunt_qr_print
from shop.views.faq_api import (
    faq_create,
    faq_delete,
    faq_list,
    faq_reorder,
    faq_toggle,
    faq_update,
)

from . import views
from .views import GooglePlaceSearchView
from .views_csp import csp_report
from .views_google_business_oauth import google_oauth_finish, google_oauth_start
from .views_offline import offline_service_worker
from .views_settings import SettingsRouterView
from .views_settings_ccv import (
    ccv_sleutel_opslaan,
    ccv_sleutel_verwijderen,
    ccv_terminal_koppel,
    ccv_terminal_ontkoppel,
)
from .views_settings_pinterminal import (
    pinterminal_discover,
    pinterminal_koppel,
    pinterminal_ontkoppel,
)
from .views_settings_pinvandaag import (
    pinvandaag_sleutel_opslaan,
    pinvandaag_sleutel_verwijderen,
    pinvandaag_terminal_koppel,
    pinvandaag_terminal_ontkoppel,
)
from .views_styleguide import (
    styleguide_backoffice,
    styleguide_kassa,
    styleguide_webshop,
)
from .views_zoeken import globaal_zoeken

app_name = "core"

urlpatterns = [
    path("taal/", language_preference, name="language"),
    path("healthz/", views.healthz, name="healthz"),
    path("offline-sw.js", offline_service_worker, name="offline_service_worker"),
    path("diagnostics/", views.diagnostics, name="diagnostics"),
    path(
        "styleguide/backoffice/",
        styleguide_backoffice,
        name="styleguide_backoffice",
    ),
    path("styleguide/webshop/", styleguide_webshop, name="styleguide_webshop"),
    path("styleguide/kassa/", styleguide_kassa, name="styleguide_kassa"),
    path("csp-report/", csp_report, name="csp_report"),
    path("settings/", SettingsRouterView.as_view(), name="settings"),
    path("zoeken/", globaal_zoeken, name="globaal_zoeken"),
    path("settings/ophaalpunt-qr/", ophaalpunt_qr_print, name="ophaalpunt-qr-print"),
    path(
        "settings/google-place-search/",
        GooglePlaceSearchView.as_view(),
        name="google_place_search",
    ),
    # FAQ API endpoints (settings)
    path("settings/api/faq/", faq_list, name="faq_list"),
    path("settings/api/faq/create/", faq_create, name="faq_create"),
    path("settings/api/faq/<int:pk>/", faq_update, name="faq_update"),
    path("settings/api/faq/<int:pk>/delete/", faq_delete, name="faq_delete"),
    path("settings/api/faq/reorder/", faq_reorder, name="faq_reorder"),
    path("settings/api/faq/toggle/", faq_toggle, name="faq_toggle"),
    # Pinterminal API endpoints (settings → betalingen)
    path(
        "settings/api/pinvandaag/sleutel/",
        pinvandaag_sleutel_opslaan,
        name="pinvandaag_sleutel_opslaan",
    ),
    path(
        "settings/api/pinvandaag/sleutel/verwijder/",
        pinvandaag_sleutel_verwijderen,
        name="pinvandaag_sleutel_verwijderen",
    ),
    path(
        "settings/api/pinvandaag/terminal/koppel/",
        pinvandaag_terminal_koppel,
        name="pinvandaag_terminal_koppel",
    ),
    path(
        "settings/api/pinvandaag/terminal/<int:pk>/ontkoppel/",
        pinvandaag_terminal_ontkoppel,
        name="pinvandaag_terminal_ontkoppel",
    ),
    path("settings/api/ccv/sleutel/", ccv_sleutel_opslaan, name="ccv_sleutel_opslaan"),
    path(
        "settings/api/ccv/sleutel/verwijder/",
        ccv_sleutel_verwijderen,
        name="ccv_sleutel_verwijderen",
    ),
    path("settings/api/ccv/terminal/koppel/", ccv_terminal_koppel, name="ccv_terminal_koppel"),
    path(
        "settings/api/ccv/terminal/<int:pk>/ontkoppel/",
        ccv_terminal_ontkoppel,
        name="ccv_terminal_ontkoppel",
    ),
    path("settings/api/pinterminal/discover/", pinterminal_discover, name="pinterminal_discover"),
    path("settings/api/pinterminal/koppel/", pinterminal_koppel, name="pinterminal_koppel"),
    path(
        "settings/api/pinterminal/<int:pk>/ontkoppel/",
        pinterminal_ontkoppel,
        name="pinterminal_ontkoppel",
    ),
    path("settings/<str:tab>/", SettingsRouterView.as_view(), name="settings_tab"),
    # Google Business Profile OAuth-start (tenant-domein, ingelogde OWNER). De
    # callback hangt op de vaste landing-host (zie urls_landing.py).
    path(
        "oauth/start/google/",
        google_oauth_start,
        name="google_oauth_start",
    ),
    path("oauth/finish/google/", google_oauth_finish, name="google_oauth_finish"),
    path("", RedirectView.as_view(url="/orders/", permanent=False), name="home"),
]
