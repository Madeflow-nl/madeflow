"""POST "Retour ontvangen" op de orderdetail (docs/features/retour.md).

Alleen binding en redirect: de regels toetst ``RetourOntvangenForm`` (buitendeur) en
``orders.services.retour_ontvangen.ontvang_retour`` (fail-closed vangnet); daarna
``retour_terugbetalen.betaal_retour_terug``. Is de retour al binnen maar het terugbetalen
mislukt, dan probeert dezelfde knop alleen het terugbetalen opnieuw.
"""

from __future__ import annotations

from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_http_methods

from core.mixins import role_required
from core.models import TenantStaff
from orders.forms_retour import RetourCodeForm, RetourOntvangenForm
from orders.models import Order, Retour
from orders.services.retour_aanmelden import RetourGeweigerd
from orders.services.retour_code import maak_retourcode
from orders.services.retour_ontvangen import AL_ONTVANGEN, ontvang_retour
from orders.services.retour_terugbetalen import betaal_retour_terug


def _bedrag(bedrag: Decimal) -> str:
    return f"€ {abs(bedrag):.2f}".replace(".", ",")


def _meld_terugbetaling(request: HttpRequest, retour: Retour) -> None:
    """Betaal terug en zeg in één zin hoe het geld teruggaat (zelfde zinnen als de creditfactuur)."""
    try:
        uitkomst = betaal_retour_terug(retour, request.user)
    except RetourGeweigerd as exc:
        messages.warning(request, f"Retour ontvangen, maar terugbetalen lukte niet: {exc}")
        return
    if uitkomst is None:
        messages.success(
            request, "Retour ontvangen. Er is niets binnen, dus er valt niets terug te betalen."
        )
        return
    bedrag = _bedrag(uitkomst.creditfactuur.total_incl_vat)
    if uitkomst.route.is_mollie:
        messages.success(request, f"Retour ontvangen. {bedrag} wordt teruggestort via Mollie.")
    else:
        messages.warning(
            request, f"Retour ontvangen. Maak {bedrag} over naar de klant. {uitkomst.route.reason}"
        )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_http_methods(["POST"])
def retour_ontvangen(request: HttpRequest, order_id: int, retour_id: int) -> HttpResponse:
    """Ontvangen (voorraad) en daarna terugbetalen (creditfactuur); eigenaar, want er gaat geld terug."""
    tenant = request.tenant  # type: ignore[attr-defined]
    retour = get_object_or_404(Retour.objects.for_tenant(tenant), pk=retour_id, order_id=order_id)
    if retour.status not in AL_ONTVANGEN:
        form = RetourOntvangenForm(request.POST, retour=retour)
        if not form.is_valid():
            messages.error(
                request, "Controleer de aantallen: er kan niet meer binnen zijn dan aangemeld."
            )
            return redirect("orders:detail", order_id=order_id)
        try:
            ontvang_retour(retour, form.regel_waarden(), request.user, request)
        except RetourGeweigerd as exc:
            messages.error(request, str(exc))
            return redirect("orders:detail", order_id=order_id)
    # Na de commit van het ontvangen: de creditfactuur-route wil geen omringende transactie.
    _meld_terugbetaling(request, retour)
    return redirect("orders:detail", order_id=order_id)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_http_methods(["POST"])
def retourcode_sturen(request: HttpRequest, order_id: int) -> HttpResponse:
    """Gratis retour sturen: code plus mail aan de klant (het label komt op rekening van de bakker)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    order = get_object_or_404(Order.objects.for_tenant(tenant), pk=order_id)
    form = RetourCodeForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Schrijf een kort bericht voor de klant (hooguit 1000 tekens).")
        return redirect("orders:detail", order_id=order_id)
    try:
        maak_retourcode(order, form.cleaned_data["bericht"], request.user, request)
    except RetourGeweigerd as exc:
        messages.error(request, str(exc))
        return redirect("orders:detail", order_id=order_id)
    messages.success(request, "De klant heeft een mail met een gratis retourcode gekregen.")
    return redirect("orders:detail", order_id=order_id)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_http_methods(["POST"])
def retourlabel_opnieuw(request: HttpRequest, order_id: int, retour_id: int) -> HttpResponse:
    """Betaalde retour zonder label (vervoerderfout): het label opnieuw laten maken."""
    from integrations.services.retour_zending import opnieuw_retourlabel

    tenant = request.tenant  # type: ignore[attr-defined]
    retour = get_object_or_404(Retour.objects.for_tenant(tenant), pk=retour_id, order_id=order_id)
    try:
        opnieuw_retourlabel(retour, request.user, request)
    except RetourGeweigerd as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Het retourlabel wordt opnieuw aangevraagd.")
    return redirect("orders:detail", order_id=order_id)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_http_methods(["POST"])
def retour_gratis_maken(request: HttpRequest, order_id: int, retour_id: int) -> HttpResponse:
    """Lopende, nog niet betaalde retour gratis maken (label op rekening van de bakker)."""
    from orders.services.retour_code import maak_retour_gratis

    tenant = request.tenant  # type: ignore[attr-defined]
    retour = get_object_or_404(Retour.objects.for_tenant(tenant), pk=retour_id, order_id=order_id)
    try:
        maak_retour_gratis(retour, request.user, request)
    except RetourGeweigerd as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "De retour is gratis. De klant krijgt het label zo per mail.")
    return redirect("orders:detail", order_id=order_id)
