"""Mijn dag > Pin niet bevestigd (docs/features/ccv-pinterminal.md, CCV_9d).

Alleen HTTP: de lijst en het afhandelen komen uit ``payments.services_pin_unconfirmed``.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from core.mixins import role_required
from core.models import TenantStaff
from orders.forms_pin_niet_bevestigd import ACTIE_BINNEN, PinNietBevestigdForm
from payments.services_pin_unconfirmed import (
    UnconfirmedPinError,
    confirm_unconfirmed_pin,
    unconfirmed_pin_payments,
    unconfirmed_pin_rows,
    write_off_unconfirmed_pin,
)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_GET
def pin_niet_bevestigd(request: HttpRequest) -> HttpResponse:
    """De pinbetalingen waarvan de aanbieder de uitkomst niet weet, oudste eerst."""
    tenant = request.tenant  # type: ignore[attr-defined]
    return render(
        request, "orders/pin_niet_bevestigd.html", {"rijen": unconfirmed_pin_rows(tenant)}
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def pin_niet_bevestigd_afhandelen(request: HttpRequest, pk: int) -> HttpResponse:
    """De eigenaar zegt wat er gebeurd is; pk uit de URL, de betaling uit de eigen lijst."""
    tenant = request.tenant  # type: ignore[attr-defined]
    al_afgehandeld = _("Deze betaling is al afgehandeld of heeft intussen een uitkomst.")
    form = PinNietBevestigdForm(request.POST, tenant=tenant)
    if not form.is_valid():
        messages.error(request, _("Bevestig eerst wat er met deze betaling gebeurd is."))
        return redirect("orders:pin_niet_bevestigd")
    payment = unconfirmed_pin_payments(tenant).filter(pk=pk).first()
    if payment is None:
        messages.error(request, al_afgehandeld)
        return redirect("orders:pin_niet_bevestigd")
    binnen = form.cleaned_data["actie"] == ACTIE_BINNEN
    try:
        if binnen:
            confirm_unconfirmed_pin(payment, actor=request.user)
        else:
            write_off_unconfirmed_pin(payment, actor=request.user)
    except UnconfirmedPinError:
        messages.error(request, al_afgehandeld)
        return redirect("orders:pin_niet_bevestigd")
    cache.delete(f"sidebar_counts:{tenant.id}")  # de teller in het menu klopt meteen
    if binnen:
        messages.success(request, _("De betaling staat op betaald."))
    else:
        messages.success(request, _("De betaling is afgeschreven."))
    return redirect("orders:pin_niet_bevestigd")
