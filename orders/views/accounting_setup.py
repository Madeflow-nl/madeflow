"""De kaart van een boekhoudkoppeling: lijsten verversen, verschillen en tussendoor-dagen.

Inrichten zelf gaat sinds 10c4a (2 dec 2026) via de boekhoudwizard.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.views.decorators.http import require_POST

from core.exceptions import AccountingSyncError
from core.mixins import role_required
from core.models import TenantStaff
from orders.forms_accounting_setup import ReadbackAcceptForm, ReconnectGapForm
from orders.models import AccountingConfig
from orders.services.providers.registry import provider_for, uses_contract


def _back() -> HttpResponse:
    return redirect("core:settings_tab", tab="boekhouding")


def _config(request: HttpRequest) -> AccountingConfig | None:
    try:
        config: AccountingConfig = request.tenant.accounting_config  # type: ignore[attr-defined]
    except AccountingConfig.DoesNotExist:
        return None
    return config if config.is_active and uses_contract(config.provider) else None


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def accounting_setup_refresh(request: HttpRequest) -> HttpResponse:
    """Haal dagboeken, btw-codes en rekeningen opnieuw op uit het pakket."""
    config = _config(request)
    if config is None:
        return _back()
    try:
        provider_for(config).setup_lists(config)
        config.save(update_fields=["credentials", "updated_at"])
        messages.success(request, "De lijsten zijn ververst.")
    except AccountingSyncError as e:
        messages.error(request, f"Verversen mislukt: {e}")
    return _back()


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def accounting_readback_accept(request: HttpRequest) -> HttpResponse:
    """ "Klopt zo" bij verwijderde of gewijzigde boekingen: niet meer melden (keuze 26 nov, 1a)."""
    from django.core.exceptions import ValidationError

    from orders.services.accounting_readback_notice import accept_readback

    form = ReadbackAcceptForm(request.POST, tenant=request.tenant)  # type: ignore[attr-defined]
    if not form.is_valid():
        messages.error(request, "Niet vastgelegd. Bekijk de melding opnieuw.")
        return _back()
    try:
        accept_readback(
            request.tenant,  # type: ignore[attr-defined]
            form.cleaned_data["kind"],
            form.cleaned_data["rows"],
            user=request.user,
            request=request,
        )
    except ValidationError as e:
        messages.error(request, f"Niet vastgelegd. {e.messages[0]}")
        return _back()
    messages.success(request, "Vastgelegd. MadeFlow meldt deze boekingen niet meer.")
    return _back()


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def accounting_reconnect_gap(request: HttpRequest) -> HttpResponse:
    """De dagen van tussendoor: stuur ze, of de boekhouder boekt ze zelf (COMMIT_6k, keuze 4a)."""
    from orders.services.accounting_reconnect_gap import choose_gap

    form = ReconnectGapForm(request.POST, tenant=request.tenant)  # type: ignore[attr-defined]
    if not form.is_valid():
        messages.error(request, "Niet vastgelegd. Kies een van de twee knoppen.")
        return _back()
    send = form.cleaned_data["keuze"] == "sturen"
    count = choose_gap(
        request.tenant,  # type: ignore[attr-defined]
        send=send,
        actor=request.user,
        request=request,
    )
    if not count:
        messages.info(request, "Er wachtten geen dagen meer op je keuze.")
    elif send:
        # Niet "vannacht": versturen kan op handmatig staan of de inrichting nog open (6l).
        messages.success(
            request, f"Vastgelegd. De {count} dagen gaan mee met de volgende verzending."
        )
    else:
        messages.success(
            request,
            f"Vastgelegd. {count} dagen boekt je boekhouder zelf; je vindt ze op de "
            'controlepagina onder "zelf boeken".',
        )
    return _back()
