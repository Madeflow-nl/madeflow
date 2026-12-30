"""OAuth2-views voor de Google Business Profile-koppeling (start + callback).

Spiegel van ``orders.views.accounting_oauth`` maar voor Google. De start-view
draait op het tenant-domein (ingelogde OWNER, ``request.tenant`` aanwezig); de
callback draait op de vaste landing-host ``madeflow.nl`` zonder tenant/sessie,
resolvet de tenant uit het state-nonce via ``GoogleOAuthCallbackForm`` en parkeert
de code; ``google_oauth_finish`` op de tenant-host wisselt hem in, alleen voor wie
de koppeling startte (BakteamROOD okt 2026, B1).
"""

from __future__ import annotations

import logging
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext

from core.forms import GoogleOAuthCallbackForm, OAuthFinishForm
from core.mixins import role_required
from core.models import GoogleBusinessConfig, Tenant, TenantStaff
from core.services.google_business_oauth import (
    exchange_code,
    fetch_accounts,
    fetch_locations,
    store_tokens,
)
from core.services.oauth_state import (
    claim_oauth_callback,
    ensure_oauth_allowed,
    park_oauth_callback,
    store_oauth_state,
)

logger = logging.getLogger(__name__)

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_SCOPE = "https://www.googleapis.com/auth/business.manage"


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def google_oauth_start(request: HttpRequest) -> HttpResponse:
    """Start de Google OAuth-flow - redirect naar de Google authorize-URL.

    Fail-closed: zonder geconfigureerde ``GOOGLE_BUSINESS_CLIENT_ID`` geen stille
    doorgang naar een kapotte Google-URL, maar terug naar de instellingen met een
    nette melding.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    client_id = getattr(settings, "GOOGLE_BUSINESS_CLIENT_ID", "")
    redirect_uri = getattr(settings, "GOOGLE_BUSINESS_REDIRECT_URI", "")
    settings_url = reverse("core:settings_tab", kwargs={"tab": "google"})
    if not client_id:
        messages.error(
            request,
            gettext("Google-koppeling is nog niet geconfigureerd. Neem contact op met support."),
        )
        return redirect(settings_url)

    ensure_oauth_allowed(tenant)
    state = store_oauth_state(tenant.pk, "google", user_id=request.user.pk)
    # access_type=offline + prompt=consent: vereist om een refresh-token te
    # krijgen (anders krijgen we alleen een kortlevend access-token).
    auth_url = (
        f"{GOOGLE_AUTH_URL}"
        f"?client_id={client_id}"
        f"&redirect_uri={redirect_uri}"
        f"&response_type=code"
        f"&scope={GOOGLE_SCOPE}"
        f"&access_type=offline"
        f"&prompt=consent"
        f"&state={state}"
    )
    return redirect(auth_url)


def _google_tab_url(tenant: Tenant) -> str:
    return tenant.get_backoffice_url() + reverse(
        "core:settings_tab", kwargs={"tab": "google"}, urlconf="bakery_backoffice.urls"
    )


def google_oauth_callback(request: HttpRequest) -> HttpResponse:
    """Google OAuth-callback (``madeflow.nl``, geen sessie): parkeren en doorsturen.

    De tenant komt uit het eenmalige state-nonce via ``GoogleOAuthCallbackForm``.
    Ingewisseld wordt pas op de tenant-host door de starter (``google_oauth_finish``).
    """
    form = GoogleOAuthCallbackForm(request.GET)
    if not form.is_valid() or form.cleaned_data["provider"] != "google":
        return HttpResponseBadRequest("Ongeldige OAuth-callback parameters")
    key = park_oauth_callback(form.cleaned_data["record"], form.cleaned_data["code"])
    if key is None:
        return HttpResponseBadRequest("Ongeldige OAuth-callback parameters")
    tenant: Tenant = form.cleaned_data["tenant"]
    finish_url = tenant.get_backoffice_url() + reverse(
        "core:google_oauth_finish", urlconf="bakery_backoffice.urls"
    )
    return redirect(f"{finish_url}?{urlencode({'k': key})}")


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def google_oauth_finish(request: HttpRequest) -> HttpResponse:
    """Rond de Google-koppeling af: wissel de code in, cache de locaties.

    Alleen dezelfde ingelogde starter op dezelfde tenant (``claim_oauth_callback``);
    anders niets opgeslagen. De accounts/locations-fetch is fail-open: mislukt die,
    dan blijft de koppeling staan (gelogd) en kan de bakker later de mapping doen.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    backoffice_url = _google_tab_url(tenant)
    form = OAuthFinishForm(request.GET)
    parked = (
        claim_oauth_callback(form.cleaned_data["k"], tenant.pk, request.user.pk, "google")
        if form.is_valid()
        else None
    )
    if parked is None:
        logger.warning("google_oauth_claim_rejected tenant=%s", tenant.pk)
        messages.error(
            request,
            gettext(
                "De koppeling kon niet worden afgerond. Start hem opnieuw vanuit Instellingen."
            ),
        )
        return redirect(f"{backoffice_url}?koppeling=google&status=mislukt")
    code = parked.code

    try:
        token_data = exchange_code(code)
    except Exception:
        logger.exception("google_oauth_token_exchange_failed")
        messages.error(request, gettext("Google koppeling mislukt. Probeer het opnieuw."))
        return redirect(f"{backoffice_url}?koppeling=google&status=mislukt")

    config, _created = GoogleBusinessConfig.objects.get_or_create(tenant=tenant)
    access_token = token_data.get("access_token", "")
    store_tokens(
        config,
        access_token=access_token,
        refresh_token_value=token_data.get("refresh_token", ""),
        expires_in=token_data.get("expires_in", 3600),
    )

    # Fail-open: haal account + locaties op en cache ze voor de mapping (COMMIT_4).
    try:
        accounts = fetch_accounts(access_token)
        if accounts:
            account = accounts[0]
            account_resource = account.get("name", "")
            config.credentials["google_account"] = account_resource
            config.credentials["account_name"] = account.get("accountName", "")
            locations = fetch_locations(access_token, account_resource)
            config.credentials["locations"] = [
                {"name": loc.get("name", ""), "title": loc.get("title", "")} for loc in locations
            ]
    except Exception:
        logger.exception("google_fetch_accounts_locations_failed")

    config.is_active = True
    config.last_error = ""
    config.save()

    messages.success(request, gettext("%(label)s succesvol gekoppeld!") % {"label": "Google"})
    return redirect(f"{backoffice_url}?koppeling=google&status=gelukt")
