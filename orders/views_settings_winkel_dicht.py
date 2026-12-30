"""Instellingen > Bestelproces > kaart "Winkel nog dicht". Alleen HTTP; de service schrijft en logt."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.utils.translation import gettext, gettext_noop
from django.views.decorators.http import require_POST

from core.forms_winkel_dicht import WinkelDichtForm
from core.mixins import role_required
from core.models import TenantStaff
from shop.services.winkel_voorbeeld import (
    nieuwe_voorbeeldlink,
    winkel_dicht_kaart,
    zet_winkel_dicht,
)

MELDINGEN = {
    "dicht": gettext_noop("De winkel is dicht. Bezoekers gaan naar je eigen website."),
    "open": gettext_noop("De winkel is open."),
    "nieuwe_link": gettext_noop("Er is een nieuwe voorbeeldlink. De oude werkt niet meer."),
}


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def winkel_dicht(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    if winkel_dicht_kaart(tenant) is None:
        raise Http404
    form = WinkelDichtForm(request.POST)
    if form.is_valid():
        actie = form.cleaned_data["actie"]
        if actie == "nieuwe_link":
            nieuwe_voorbeeldlink(tenant, request.user)  # type: ignore[arg-type]
        else:
            zet_winkel_dicht(tenant, actie == "dicht", request.user)  # type: ignore[arg-type]
        messages.success(request, gettext(MELDINGEN[actie]))
    else:
        messages.error(request, gettext("Dat lukte niet. Probeer het opnieuw."))
    return redirect("core:settings_tab", tab="bestelproces")
