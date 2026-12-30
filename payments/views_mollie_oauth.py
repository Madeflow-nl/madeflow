"""HTTP-laag voor de Mollie Connect (OAuth) koppeling.

Twee views, gespiegeld op de boekhoud-OAuth (`orders/views/accounting_oauth.py`):

- ``mollie_oauth_start``: owner-only, draait op het tenant-domein, bouwt de
  authorize-URL via de service en redirect de bakker naar Mollie.
- ``mollie_oauth_callback``: host-vast op de landing-host (``madeflow.nl``), geen
  sessie/login. Parkeert de code en stuurt door naar ``mollie_oauth_finish``.
- ``mollie_oauth_finish``: op de tenant-host, alleen voor wie de koppeling startte
  (BakteamROOD okt 2026, B1); wisselt in en redirect terug naar de Betaling-tab
  met ``?koppeling=mollie&status=``.

Geen ``request.GET.get``; geen user-supplied redirect (het doel komt uit de
DB-afgeleide backoffice-host). Zie docs/features/mollie-connect.md.
"""

from __future__ import annotations

from urllib.parse import urlencode

from django.apps import apps
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.http import require_POST

from core.forms import OAuthFinishForm
from core.logging import get_logger
from core.mixins import role_required
from core.models import Tenant, TenantStaff
from core.services.oauth_state import (
    RETURN_TO_ONBOARDING,
    RETURN_TO_SETTINGS,
    claim_oauth_callback,
    park_oauth_callback,
)
from payments.forms import MollieOAuthCallbackForm
from payments.models import TenantPaymentSettings
from payments.mollie_oauth import (
    MollieOAuthError,
    build_authorize_url,
    disconnect,
    get_valid_mollie_client,
    handle_callback,
)

logger = get_logger(__name__)


def _betalingen_tab_url(tenant: Tenant) -> str:
    """Absolute URL van de Betaling-instellingen-tab op de backoffice-host."""
    return tenant.get_backoffice_url() + reverse(
        "core:settings_tab", kwargs={"tab": "betalingen"}, urlconf="bakery_backoffice.urls"
    )


def _callback_return_url(tenant: Tenant, return_to: str, status: str) -> str:
    """Server-gekozen terugkeer-URL na de callback (geen user-URL → geen open-redirect).

    ``"onboarding"`` → de wizard (de koppelrij toont zelf de status); anders de
    Betaling-tab met ``?koppeling=mollie&status=`` zoals voorheen.
    """
    # De wizard hoort bij de private app onboarding; zonder die app de gewone tab.
    if return_to == RETURN_TO_ONBOARDING and apps.is_installed("onboarding"):
        return tenant.get_backoffice_url() + reverse(
            "onboarding_wizard", urlconf="bakery_backoffice.urls"
        )
    return f"{_betalingen_tab_url(tenant)}?koppeling=mollie&status={status}"


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def mollie_oauth_start(request: HttpRequest) -> HttpResponse:
    """Start de Mollie OAuth-flow: redirect naar de Mollie authorize-URL."""
    tenant = request.tenant  # type: ignore[attr-defined]
    betalingen_url = _betalingen_tab_url(tenant)
    try:
        auth_url = build_authorize_url(tenant, user_id=request.user.pk)
    except MollieOAuthError:
        logger.warning("mollie_oauth_start_not_configured", tenant=tenant.pk)
        messages.error(
            request,
            gettext("De Mollie-koppeling is nog niet beschikbaar. Probeer het later opnieuw."),
        )
        return redirect(f"{betalingen_url}?koppeling=mollie&status=fout")
    return redirect(auth_url)


def mollie_oauth_callback(request: HttpRequest) -> HttpResponse:
    """Verwerk de Mollie OAuth-callback (host-vast, geen sessie): parkeren en doorsturen.

    Fail-closed: een ontbrekend/verlopen/hergebruikt/verkeerd-provider nonce maakt
    de Form invalid -> 400, niets opgeslagen. Een door de bakker geweigerde
    toestemming (``error`` in de querystring) keert netjes terug naar de tab.
    Een geldige code wordt hier niet ingewisseld maar geparkeerd voor de starter
    op de tenant-host (``mollie_oauth_finish``, B1).
    """
    form = MollieOAuthCallbackForm(request.GET)
    if not form.is_valid():
        return HttpResponseBadRequest("Ongeldige Mollie OAuth-callback.")

    tenant = form.cleaned_data["tenant"]
    return_to = form.cleaned_data.get("return_to", RETURN_TO_SETTINGS)

    if form.cleaned_data.get("error"):
        # Toestemming geweigerd: geen halve staat opgeslagen.
        return redirect(_callback_return_url(tenant, return_to, "fout"))

    key = park_oauth_callback(form.cleaned_data["record"], form.cleaned_data["code"])
    if key is None:
        return HttpResponseBadRequest("Ongeldige Mollie OAuth-callback.")
    finish_url = tenant.get_backoffice_url() + reverse(
        "payments:mollie_oauth_finish", urlconf="bakery_backoffice.urls"
    )
    return redirect(f"{finish_url}?{urlencode({'k': key})}")


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def mollie_oauth_finish(request: HttpRequest) -> HttpResponse:
    """Rond de Mollie-koppeling af op de tenant-host, alleen voor wie hem startte.

    Mislukte claim (andere gebruiker, andere tenant, verlopen of al gebruikt):
    niets ingewisseld, melding en terug naar de Betaling-tab.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    form = OAuthFinishForm(request.GET)
    parked = (
        claim_oauth_callback(form.cleaned_data["k"], tenant.pk, request.user.pk, "mollie")
        if form.is_valid()
        else None
    )
    if parked is None:
        logger.warning("mollie_oauth_claim_rejected", tenant=tenant.pk)
        messages.error(
            request,
            gettext(
                "De koppeling kon niet worden afgerond. Start hem opnieuw vanuit Instellingen."
            ),
        )
        return redirect(_callback_return_url(tenant, RETURN_TO_SETTINGS, "fout"))

    handle_callback(tenant, parked.code)

    payment_settings = TenantPaymentSettings.objects.get(tenant=tenant)
    status = (
        "gelukt"
        if payment_settings.mollie_oauth_status
        == TenantPaymentSettings.MOLLIE_OAUTH_STATUS_CONNECTED
        else "fout"
    )
    return redirect(_callback_return_url(tenant, parked.return_to, status))


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def mollie_test_connection(request: HttpRequest) -> JsonResponse:
    """Test de Mollie-OAuth-koppeling met een mini-settlements-call.

    Parameterloze actie-POST (geen user-input -> geen Form, precedent
    ``accounting_test_connection``). Bij fout wordt de status op "fout" + de reden
    gezet zodat de card de werkelijkheid toont na herladen.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        client = get_valid_mollie_client(tenant)
        client.settlements.list(limit=1)
    except MollieOAuthError:
        return JsonResponse({"success": False, "error": gettext("Geen Mollie-koppeling actief.")})
    except Exception as exc:
        logger.warning("mollie_test_connection_failed", tenant=tenant.pk, error=str(exc))
        payment_settings = TenantPaymentSettings.objects.get(tenant=tenant)
        payment_settings.mollie_oauth_status = TenantPaymentSettings.MOLLIE_OAUTH_STATUS_ERROR
        payment_settings.mollie_oauth_last_error = "Koppeling verlopen - verbind opnieuw."
        payment_settings.save(
            update_fields=["mollie_oauth_status", "mollie_oauth_last_error", "updated_at"]
        )
        return JsonResponse({"success": False, "error": gettext("Verbinding mislukt.")})
    return JsonResponse({"success": True})


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def mollie_disconnect(request: HttpRequest) -> JsonResponse:
    """Ontkoppel de Mollie-OAuth-koppeling (creds + status wissen via de service)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    disconnect(tenant)
    return JsonResponse({"success": True})
