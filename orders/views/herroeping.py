"""POST: de bakker verwerkt een herroeping vanaf de orderdetail (docs/features/herroeping.md).

Alleen binding, redirect en meldingen; de regels zitten in
``orders.services.herroeping_verwerken``. Eigenaar, want er gaat geld terug.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_http_methods

from core.logging import get_logger
from core.mixins import role_required
from core.models import TenantStaff
from orders.forms_herroeping import HerroepingVerwerkenForm
from orders.models import Herroeping
from orders.services.herroeping_verwerken import VerwerkenGeweigerd, verwerk_herroeping

logger = get_logger(__name__)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_http_methods(["POST"])
def herroeping_verwerken(request: HttpRequest, order_id: int, herroeping_id: int) -> HttpResponse:
    """Annuleren en terugbetalen, of op verwerkt zetten; daarna terug naar de bestelling."""
    from orders.services.order_status import InvalidTransitionError

    tenant = request.tenant  # type: ignore[attr-defined]
    herroeping = get_object_or_404(
        Herroeping.objects.for_tenant(tenant).select_related("order"),
        pk=herroeping_id,
        order_id=order_id,
    )
    form = HerroepingVerwerkenForm(request.POST, herroeping=herroeping)
    if not form.is_valid():
        fouten = [str(fout) for fout in form.non_field_errors()] or ["Kies een actie."]
        messages.error(request, " ".join(fouten))
        return redirect("orders:detail", order_id=order_id)
    try:
        uitkomst = verwerk_herroeping(
            tenant,
            herroeping,
            actie=form.cleaned_data["actie"],
            actor=request.user,
            request=request,
        )
    except (VerwerkenGeweigerd, InvalidTransitionError, ValueError) as exc:
        messages.error(request, str(exc))
        return redirect("orders:detail", order_id=order_id)
    messages.success(request, _melding(uitkomst))
    return redirect("orders:detail", order_id=order_id)


def _melding(uitkomst: dict[str, object]) -> str:
    if uitkomst.get("al_verwerkt"):
        return "Deze herroeping was al verwerkt."
    if not uitkomst.get("geannuleerd"):
        return "De herroeping staat op verwerkt. Je kunt de bestelling weer versturen."
    if uitkomst.get("refund_error"):
        return (
            "Bestelling geannuleerd. De terugbetaling lukte niet; probeer het opnieuw bij"
            " Betalingen op deze bestelling."
        )
    if uitkomst.get("refund"):
        return "Bestelling geannuleerd. De terugbetaling is in behandeling bij Mollie."
    if not uitkomst.get("geld_binnen"):
        return "Bestelling geannuleerd. Er was nog niets betaald, dus er hoeft niets terug."
    return "Bestelling geannuleerd. Er was geen online betaling: betaal de klant zelf terug."
