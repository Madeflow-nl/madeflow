from __future__ import annotations

from django.apps import apps
from django.conf import settings
from django.urls import include, path

from core.services.oauth_doorsturen import stuur_door_naar_installatie
from core.views_google_business_oauth import google_oauth_callback
from integrations.services.zending_status import VERVOERDER_WEBHOOK_PREFIX
from integrations.views.vervoerder_webhook import vervoerder_webhook
from orders.services.accounting_oauth import MONEYBIRD_PAID_WEBHOOK_PATH
from orders.services.providers.exact_webhooks import EXACT_WEBHOOK_PATH
from orders.views.accounting_oauth import (
    exact_oauth_callback,
    moneybird_oauth_callback,
)
from orders.views.exact_webhook import exact_webhook
from orders.views.moneybird_webhook import moneybird_invoice_webhook
from orders.views.snelstart_webhook import (
    SNELSTART_LIFECYCLE_WEBHOOK_PATH,
    snelstart_lifecycle_webhook,
)
from payments.views_mollie_oauth import mollie_oauth_callback

urlpatterns = [
    # OAuth-callbacks van de boekhoudkoppeling: de provider redirect altijd naar
    # de vaste host madeflow.nl, waar request.tenant None is. De tenant komt uit
    # het getekende state-nonce (zie OAuthCallbackForm), niet uit host/sessie.
    path(
        "oauth/callback/moneybird/",
        stuur_door_naar_installatie(moneybird_oauth_callback),
        name="moneybird_oauth_callback",
    ),
    path(
        "oauth/callback/exact/",
        stuur_door_naar_installatie(exact_oauth_callback),
        name="exact_oauth_callback",
    ),
    path(
        "oauth/callback/google/",
        stuur_door_naar_installatie(google_oauth_callback),
        name="google_oauth_callback",
    ),
    path(
        "oauth/callback/mollie/",
        stuur_door_naar_installatie(mollie_oauth_callback),
        name="mollie_oauth_callback",
    ),
    # Inkomend Moneybird paid-webhook (cross-domain). Pad-constante komt uit de
    # registratie-service zodat registratie-URL en route niet uit elkaar lopen.
    # ``path()`` wil geen leidende slash, dus lstrip("/") op de constante.
    path(
        MONEYBIRD_PAID_WEBHOOK_PATH.lstrip("/"),
        moneybird_invoice_webhook,
        name="moneybird_invoice_webhook",
    ),
    # Exact Online-webhook (COMMIT_16a); uit zolang EXACT_WEBHOOK_SECRET leeg is.
    path(EXACT_WEBHOOK_PATH.lstrip("/"), exact_webhook, name="exact_webhook"),
    # Statusupdates van de vervoerder (verzendkoppeling.md); publiek_id + token in de URL.
    path(
        VERVOERDER_WEBHOOK_PREFIX.lstrip("/") + "<uuid:publiek_id>/<str:token>/",
        vervoerder_webhook,
        name="vervoerder_webhook",
    ),
    # SnelStart partner-lifecycle-webhook (accept-all stub; cross-domain).
    path(
        SNELSTART_LIFECYCLE_WEBHOOK_PATH.lstrip("/"),
        snelstart_lifecycle_webhook,
        name="snelstart_lifecycle_webhook",
    ),
    # Mail-webhooks (Mailgun/Postmark) en de dead-letterlijst op de platformhost. Kern:
    # stond eerder onder landing.urls, sinds D5b hier zodat hij ook zonder landing bestaat.
    path("notifications/", include("notifications.urls")),
]

# Private MadeFlow-apps (D5b): LinkedIn-callback en de verkoopsite alleen als ze geladen
# zijn. De koppelings-callbacks hierboven horen bij de kern.
if apps.is_installed("linkedin"):
    from linkedin.views import linkedin_oauth_callback

    urlpatterns.append(
        path(
            "oauth/callback/linkedin/",
            stuur_door_naar_installatie(linkedin_oauth_callback),
            name="linkedin_oauth_callback",
        )
    )
if apps.is_installed("landing"):
    urlpatterns.append(path("", include("landing.urls")))

# Lokaal (DEBUG) ook /media/ serveren, zoals bakery_backoffice/urls.py: de uitlegfilms op /films/<id>/ en
# /hulp/ spelen mp4's uit media/films/. In productie serveert Caddy /media/films/* voor elke host.
if settings.DEBUG:
    from django.conf.urls.static import static

    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
