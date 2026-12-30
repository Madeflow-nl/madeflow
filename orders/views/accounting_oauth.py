"""OAuth2 callback views voor boekhoudkoppelingen (Moneybird, Exact Online)."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlencode

import requests
from django.apps import apps
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext

from core.forms import OAuthFinishForm
from core.mixins import role_required
from core.models import Tenant, TenantStaff
from core.services.oauth_guest import park_guest_callback
from core.services.oauth_state import (
    RETURN_TO_ACCOUNTING_WIZARD,
    RETURN_TO_ONBOARDING,
    claim_oauth_callback,
    park_oauth_callback,
)
from orders.forms import OAuthCallbackForm
from orders.models import AccountingConfig
from orders.services.accounting_oauth import (
    AccountingOAuthNotConfiguredError,
    build_accounting_authorize_url,
    register_moneybird_paid_webhook,
    store_tokens,
)
from orders.services.accounting_reconnect_gap import mark_gap, reconnecting
from orders.services.accounting_tax_setup import build_sales_tax_rate_map
from orders.services.exact_connect import begin_connection
from orders.services.exact_token_chain import store_from_authorization
from orders.services.providers import exact_setup
from orders.services.providers.moneybird import (
    fetch_ledger_accounts as fetch_moneybird_ledger_accounts,
)

logger = logging.getLogger(__name__)

MONEYBIRD_TOKEN_URL = "https://moneybird.com/oauth/token"
MONEYBIRD_API_BASE = "https://moneybird.com/api/v2"

EXACT_TOKEN_URL = "https://start.exactonline.nl/api/oauth2/token"
EXACT_API_BASE = "https://start.exactonline.nl/api/v1"


def _accounting_return_url(tenant: Tenant, return_to: str, provider: str, status: str) -> str:
    """Server-gekozen terugkeer-URL na de callback (geen user-URL → geen open-redirect).

    ``"onboarding"`` → de wizard (de koppelrij toont zelf de status); anders de
    boekhouding-tab met ``?koppeling=<provider>&status=`` (daar staan de koppeling en de inrichtkaart).
    """
    if return_to == RETURN_TO_ACCOUNTING_WIZARD:
        # Terug naar stap 2 (koppelen) van de boekhoudwizard; die toont zelf de status.
        wizard = reverse("orders:setup_wizard", urlconf="bakery_backoffice.urls")
        return f"{tenant.get_backoffice_url()}{wizard}?step=2"
    # De wizard hoort bij de private app onboarding; zonder die app de gewone tab.
    if return_to == RETURN_TO_ONBOARDING and apps.is_installed("onboarding"):
        return tenant.get_backoffice_url() + reverse(
            "onboarding_wizard", urlconf="bakery_backoffice.urls"
        )
    tab_url = tenant.get_backoffice_url() + reverse(
        "core:settings_tab", kwargs={"tab": "boekhouding"}, urlconf="bakery_backoffice.urls"
    )
    return f"{tab_url}?koppeling={provider}&status={status}"


def _start_or_explain(request: HttpRequest, tenant: Tenant, provider: str) -> HttpResponse:
    """Naar de provider, of terug met een melding als de koppeling hier niet is ingesteld."""
    try:
        return redirect(build_accounting_authorize_url(tenant, provider, user_id=request.user.pk))
    except AccountingOAuthNotConfiguredError as exc:
        messages.error(request, str(exc))
        return redirect(_accounting_return_url(tenant, "settings", provider, "niet_ingesteld"))


def _auto_match_ledger_accounts(
    tenant: Any,
    config: AccountingConfig,
    accounts: list[dict[str, str]],
    key_field: str,
    value_field: str,
    *,
    standard_roles: bool = True,
    preserve_all: bool = False,
) -> None:
    """Auto-match ProductCategory.ledger_category tegen opgehaalde rekeningen.

    ``standard_roles=False`` slaat de vaste rollen (1300, 1600) over: bij Exact zijn dat in het
    standaardschema Debiteuren en Crediteuren, niet de tussenrekening en de btw-rekening.
    ``preserve_all=True`` behoudt elke bestaande keuze waarvan de rekening nog bestaat en vult
    alleen aan (herkoppelen wist de inrichting niet).

    Bouwt mapping: {"8001": "provider_id_123", ...} in credentials["ledger_accounts_mapping"].
    """
    from products.models import ProductCategory

    # Bouw lookup: rekeningnummer -> provider ID
    account_lookup: dict[str, str] = {}
    for acc in accounts:
        key = acc.get(key_field, "")
        if key:
            account_lookup[key] = acc.get(value_field, "")

    # Behoud de systeemrekeningen (1300/1600/kas/bitcoin en omzet per tarief) die de
    # bakker koos, zolang die rekening in de opgehaalde lijst nog bestaat: herkoppelen
    # (bijv. na een verlopen token) mag die keuzes niet stil wissen (koude blik 27 sep).
    from orders.services.accounting_ledger_options import SYSTEM_LEDGER_KEY_SET

    known_ids = {str(acc.get(value_field, "")) for acc in accounts}
    existing = (config.credentials or {}).get("ledger_accounts_mapping") or {}
    mapping: dict[str, str] = {
        key: str(value)
        for key, value in existing.items()
        if (preserve_all or key in SYSTEM_LEDGER_KEY_SET) and str(value) in known_ids
    }
    categories = ProductCategory.objects.filter(tenant=tenant).exclude(ledger_category="")
    for cat in categories:
        if cat.ledger_category in account_lookup and not (
            preserve_all and cat.ledger_category in mapping
        ):
            mapping[cat.ledger_category] = account_lookup[cat.ledger_category]
            logger.info(
                "auto_match_ledger: %s -> %s",
                cat.ledger_category,
                account_lookup[cat.ledger_category],
            )

    # Standaard rekeningen: debiteuren (1300), BTW (1600/1601/1602/1606)
    for standard in ["1300", "1600", "1601", "1602", "1606"] if standard_roles else []:
        if standard in account_lookup and standard not in mapping:
            mapping[standard] = account_lookup[standard]

    config.credentials["ledger_accounts_mapping"] = mapping


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def moneybird_oauth_start(request: HttpRequest) -> HttpResponse:
    """Start Moneybird OAuth flow — redirect naar Moneybird authorize URL."""
    tenant = request.tenant  # type: ignore[attr-defined]
    return _start_or_explain(request, tenant, "moneybird")


def _park_and_forward(request: HttpRequest, provider: str) -> HttpResponse:
    """Callback op ``madeflow.nl``: parkeer de code en stuur door naar de tenant-host.

    Hier is geen sessie, dus hier valt niet te zien wie de koppeling goedkeurde.
    Daarom geen inwisseling meer op deze host (BakteamROOD okt 2026, B1): de code
    wacht onder een eenmalige sleutel tot dezelfde ingelogde starter hem op de
    tenant-host claimt (``accounting_oauth_finish``). Ongeldige state, andere
    provider of een state zonder starter = 400, niets geparkeerd.
    """
    form = OAuthCallbackForm(request.GET)
    if not form.is_valid() or form.cleaned_data["provider"] != provider:
        return HttpResponseBadRequest("Ongeldige OAuth-callback parameters")
    record = form.cleaned_data["record"]
    tenant: Tenant = form.cleaned_data["tenant"]
    if record.guest is not None:
        # Een boekhouder met een code (V6): eigen parkeerplek, afronden in zijn eigen browser.
        key = park_guest_callback(record, form.cleaned_data["code"])
        name, kwargs = "orders:setup_wizard_accountant_connect_finish", {}
    else:
        key = park_oauth_callback(record, form.cleaned_data["code"])
        name, kwargs = "orders:accounting_oauth_finish", {"provider": provider}
    if key is None:
        return HttpResponseBadRequest("Ongeldige OAuth-callback parameters")
    finish_url = tenant.get_backoffice_url() + reverse(
        name, kwargs=kwargs, urlconf="bakery_backoffice.urls"
    )
    return redirect(f"{finish_url}?{urlencode({'k': key})}")


def moneybird_oauth_callback(request: HttpRequest) -> HttpResponse:
    """Moneybird-callback (cross-domain, ``madeflow.nl``): parkeren en doorsturen."""
    return _park_and_forward(request, "moneybird")


def exact_oauth_callback(request: HttpRequest) -> HttpResponse:
    """Exact Online-callback (cross-domain, ``madeflow.nl``): parkeren en doorsturen."""
    return _park_and_forward(request, "exact")


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def accounting_oauth_finish(request: HttpRequest, provider: str) -> HttpResponse:
    """Rond de koppeling af op de tenant-host, alleen voor wie hem startte.

    ``claim_oauth_callback`` geeft de geparkeerde code alleen terug aan dezelfde
    ingelogde gebruiker op dezelfde tenant; anders niets opgeslagen en een
    melding. Een bakker die via een phishinglink een vreemde koppeling goedkeurt,
    landt hier niet ingelogd of als een ander, dus er gebeurt niets.
    """
    if provider not in ("moneybird", "exact"):
        raise Http404("Onbekende boekhoud-provider.")
    tenant = request.tenant  # type: ignore[attr-defined]
    form = OAuthFinishForm(request.GET)
    parked = (
        claim_oauth_callback(form.cleaned_data["k"], tenant.pk, request.user.pk, provider)
        if form.is_valid()
        else None
    )
    if parked is None:
        logger.warning("accounting_oauth_claim_rejected provider=%s tenant=%s", provider, tenant.pk)
        messages.error(
            request,
            gettext(
                "De koppeling kon niet worden afgerond. Start hem opnieuw vanuit Instellingen."
            ),
        )
        return redirect(_accounting_return_url(tenant, "settings", provider, "mislukt"))
    if provider == "moneybird":
        return _complete_moneybird(request, tenant, parked.code, parked.return_to)
    return _complete_exact(request, tenant, parked.code, parked.return_to)


def _complete_moneybird(
    request: HttpRequest, tenant: Tenant, code: str, return_to: str
) -> HttpResponse:
    """Wissel de Moneybird-code in en sla de koppeling op (na een geslaagde claim)."""
    # Exchange code for tokens
    client_id = getattr(settings, "MONEYBIRD_CLIENT_ID", "")
    client_secret = getattr(settings, "MONEYBIRD_CLIENT_SECRET", "")
    redirect_uri = getattr(settings, "MONEYBIRD_REDIRECT_URI", "")

    try:
        resp = requests.post(
            MONEYBIRD_TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
            },
            timeout=15,
        )
        resp.raise_for_status()
        token_data: dict[str, Any] = resp.json()
    except Exception as e:
        logger.exception("moneybird_oauth_token_exchange_failed")
        messages.error(request, gettext("Moneybird koppeling mislukt: %(fout)s") % {"fout": e})
        return redirect(_accounting_return_url(tenant, return_to, "moneybird", "mislukt"))

    # Get or create AccountingConfig
    config, _created = AccountingConfig.objects.get_or_create(
        tenant=tenant,
        defaults={"provider": "moneybird"},
    )
    # Na ontkoppelen wachten de dagen van tussendoor op de bakker (koude blik 6k, keuze 2a).
    was_off = reconnecting(config)
    config.provider = "moneybird"
    config.approval_pending = False

    # Store tokens
    store_tokens(
        config,
        access_token=token_data.get("access_token", ""),
        refresh_token_value=token_data.get("refresh_token", ""),
        expires_in=token_data.get("expires_in", 3600),
    )

    # Fetch administration_id
    try:
        headers = {"Authorization": f"Bearer {token_data['access_token']}"}
        admin_resp = requests.get(
            f"{MONEYBIRD_API_BASE}/administrations.json",
            headers=headers,
            timeout=15,
        )
        admin_resp.raise_for_status()
        administrations = admin_resp.json()
        if administrations:
            config.credentials["administration_id"] = str(administrations[0]["id"])
    except Exception:
        logger.exception("moneybird_fetch_administration_failed")

    # Fetch tax rates and cache them
    try:
        admin_id = config.credentials.get("administration_id", "")
        if admin_id:
            tax_resp = requests.get(
                f"{MONEYBIRD_API_BASE}/{admin_id}/tax_rates.json",
                headers=headers,
                timeout=15,
            )
            tax_resp.raise_for_status()
            config.credentials["tax_rates"] = build_sales_tax_rate_map(tax_resp.json())
    except Exception:
        logger.exception("moneybird_fetch_tax_rates_failed")

    # Fetch ledger accounts and auto-match. De fetch is geëxtraheerd naar de
    # provider-laag (gedeeld met de ververs-actie); de auto-match blijft hier,
    # want die hoort alleen bij connect, niet bij verversen. De try/except slikt
    # een mislukte fetch zodat de koppeling staat (connect-gedrag ongewijzigd).
    try:
        ledger_accounts = fetch_moneybird_ledger_accounts(config)
        _auto_match_ledger_accounts(
            tenant, config, ledger_accounts, key_field="account_id", value_field="id"
        )
    except Exception:
        logger.exception("moneybird_fetch_ledger_accounts_failed")

    # Rekeningenlijst voor de bitcoin-tegenrekening. Fail-open zoals hierboven:
    # een mislukte fetch laat de koppeling gewoon staan.
    try:
        from orders.services.providers.moneybird import fetch_financial_accounts

        fetch_financial_accounts(config)
    except Exception:
        logger.exception("moneybird_fetch_financial_accounts_failed")

    if was_off:
        mark_gap(config, config.credentials, actor=request.user, request=request)
    config.is_active = True
    config.last_error = ""
    config.save()

    mapping = (config.credentials or {}).get("ledger_accounts_mapping", {})
    if not mapping:
        messages.warning(
            request,
            gettext(
                "Koppeling gelukt, maar er zijn geen grootboekrekeningen automatisch gematcht. "
                "Stel ledger_category in op je productcategorieen via Instellingen > Producten."
            ),
        )

    # Webhook-registratie is fail-open: een mislukte registratie laat de
    # koppeling staan (gelogd in de service), zodat de bakker niet vastloopt.
    register_moneybird_paid_webhook(config)

    messages.success(request, gettext("%(label)s succesvol gekoppeld!") % {"label": "Moneybird"})
    return redirect(_accounting_return_url(tenant, return_to, "moneybird", "gelukt"))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def exact_oauth_start(request: HttpRequest) -> HttpResponse:
    """Start Exact Online OAuth flow."""
    tenant = request.tenant  # type: ignore[attr-defined]
    return _start_or_explain(request, tenant, "exact")


def load_exact_ledgers(tenant: Tenant, config: AccountingConfig) -> None:
    """Haal de rekeningen van de gekozen administratie op en vul de categorie-koppeling aan."""
    # Via de inrichting: alle pagina's, met het rekeningtype dat de inrichtkaart nodig heeft.
    gl_accounts = exact_setup.fetch_lists(config)["accounts"]
    _auto_match_ledger_accounts(
        tenant,
        config,
        gl_accounts,
        key_field="code",
        value_field="id",
        standard_roles=False,
        preserve_all=True,
    )


def exchange_exact_code(code: str) -> dict[str, Any]:
    """Wissel een Exact-autorisatiecode in voor tokens; fouten gaan door naar de aanroeper."""
    resp = requests.post(
        EXACT_TOKEN_URL,
        data={
            "grant_type": "authorization_code",
            "client_id": getattr(settings, "EXACT_CLIENT_ID", ""),
            "client_secret": getattr(settings, "EXACT_CLIENT_SECRET", ""),
            "code": code,
            "redirect_uri": getattr(settings, "EXACT_REDIRECT_URI", ""),
        },
        timeout=15,
    )
    resp.raise_for_status()
    token_data: dict[str, Any] = resp.json()
    return token_data


def connect_exact(
    config: AccountingConfig, token_data: dict[str, Any], *, actor: Any, request: HttpRequest
) -> bool:
    """Gebruiker, tokenketen en administratie; True = administratie vast en rekeningen geladen.

    De tokenketen hoort bij de Exact-gebruiker (gedeeld als hij meerdere zaken koppelt); zonder
    gebruiker geen koppeling. Fouten gaan door naar de aanroeper.
    """
    headers = {
        "Authorization": f"Bearer {token_data['access_token']}",
        "Accept": "application/json",
    }
    me_resp = requests.get(
        f"{EXACT_API_BASE}/current/Me?$select=CurrentDivision,UserID",
        headers=headers,
        timeout=15,
    )
    me_resp.raise_for_status()
    me = (me_resp.json().get("d", {}).get("results") or [{}])[0]
    store_from_authorization(
        config,
        str(token_data.get("access_token") or ""),
        str(token_data.get("refresh_token") or ""),
        str(me.get("UserID") or ""),
    )
    activated = begin_connection(
        config, str(me.get("CurrentDivision") or ""), actor=actor, request=request
    )
    if activated:
        load_exact_ledgers(config.tenant, config)
    return activated


def _complete_exact(
    request: HttpRequest, tenant: Tenant, code: str, return_to: str
) -> HttpResponse:
    """Wissel de Exact-code in en sla de koppeling op (na een geslaagde claim)."""
    try:
        token_data = exchange_exact_code(code)
    except Exception as e:
        logger.exception("exact_oauth_token_exchange_failed")
        messages.error(request, gettext("Exact Online koppeling mislukt: %(fout)s") % {"fout": e})
        return redirect(_accounting_return_url(tenant, return_to, "exact", "mislukt"))

    config, _created = AccountingConfig.objects.get_or_create(
        tenant=tenant,
        defaults={"provider": "exact"},
    )
    config.provider = "exact"
    # De eigenaar koppelt zelf: geen slot van een boekhouderkoppeling erven (koude blik 4 dec, 3).
    config.approval_pending = False

    try:
        activated = connect_exact(config, token_data, actor=request.user, request=request)
    except Exception:
        # Geen halve koppeling: zonder gebruiker, administratie en rekeningen staat hij uit.
        logger.exception("exact_connect_failed")
        config.is_active = False
        config.save()
        messages.error(
            request,
            "Exact Online koppeling mislukt: gegevens uit Exact niet op te halen. Probeer opnieuw.",
        )
        return redirect(_accounting_return_url(tenant, return_to, "exact", "mislukt"))

    config.save()
    if not activated:
        messages.info(request, "Kies in welke administratie MadeFlow boekt.")
        return redirect(_accounting_return_url(tenant, return_to, "exact", "kies_administratie"))
    from orders.services.providers.exact_rights import check_rights_after_connect

    check_rights_after_connect(config)

    messages.success(request, gettext("%(label)s succesvol gekoppeld!") % {"label": "Exact Online"})
    return redirect(_accounting_return_url(tenant, return_to, "exact", "gelukt"))
