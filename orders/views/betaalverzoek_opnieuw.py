"""Knop "Betaalverzoek opnieuw sturen" op order-detail (HTTP-kant).

De logica (oude link archiveren, nieuwe link, mail, log) zit in
``orders/services/order_payment_link_opnieuw.py``.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from core.mixins import role_required
from core.models import TenantStaff
from core.templatetags.core_tags import bedrag
from orders.models import Order
from orders.services import order_payment_link_opnieuw as opnieuw


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_POST
def betaalverzoek_opnieuw(request: HttpRequest, order_id: int) -> HttpResponse:
    """Stuur een nieuw betaalverzoek voor het actuele totaal; de oude link vervalt."""
    tenant = request.tenant  # type: ignore[attr-defined]
    order = get_object_or_404(
        Order.objects.for_tenant(tenant).select_related("customer"), pk=order_id
    )
    actor = request.user if request.user.is_authenticated else None
    uitkomst = opnieuw.stuur_betaalverzoek_opnieuw(order, actor=actor, request=request)

    if uitkomst.status == opnieuw.VERSTUURD:
        messages.success(
            request,
            _(
                "Nieuw betaalverzoek van %(bedrag)s verstuurd naar %(email)s. De oude link werkt niet meer."
            )
            % {"bedrag": bedrag(uitkomst.bedrag), "email": order.customer.email},
        )
    elif uitkomst.status == opnieuw.AL_BETAALD:
        messages.info(
            request,
            _("De klant heeft de vorige betaallink al betaald. Er is geen nieuw verzoek gestuurd."),
        )
    elif uitkomst.status == opnieuw.ARCHIVEREN_MISLUKT:
        messages.error(
            request,
            _(
                "De oude betaallink kon niet bij Mollie worden ingetrokken. Er is niets "
                "veranderd en er is geen mail gestuurd. Probeer het later opnieuw."
            ),
        )
    elif uitkomst.status == opnieuw.LINK_MISLUKT:
        messages.warning(
            request,
            _(
                "De oude betaallink is ingetrokken, maar de nieuwe kon niet worden gemaakt. "
                "Er is geen mail gestuurd. Probeer het opnieuw."
            ),
        )
    elif uitkomst.status == opnieuw.TE_LAAT:
        messages.error(
            request,
            _(
                "De betaaltermijn van deze bestelling loopt binnen het uur af; de nachtelijke "
                "ronde annuleert hem daarna automatisch. Er is geen nieuw betaalverzoek gestuurd."
            ),
        )
    else:
        messages.error(request, _("Voor deze bestelling kan geen betaalverzoek worden gestuurd."))
    return redirect("orders:detail", order_id=order.pk)
