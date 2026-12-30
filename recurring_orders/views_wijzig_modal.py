"""Backoffice: het fragment van de wijzig-modal van één vaste bestelling.

Eigen module zodat `views.py` niet meegroeit (ADR-0007). Alleen lezen: de data
komt uit `wijzig_formulier` (klant-context), opslaan gaat via de API
(`POST /api/order-schedules/<id>/wijzig/`). Pas geladen als de bakker op
Wijzigen klikt, zodat het overzicht en het paneel er niet zwaarder van worden.
"""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, render

from core.mixins import role_required
from core.models import TenantStaff
from recurring_orders.models import OrderSchedule
from recurring_orders.services.wijzig_formulier import wijzig_formulier


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
def schedule_wijzigen_fragment(request: HttpRequest, pk: int) -> HttpResponse:
    """De modal met de huidige vaste bestelling; alleen een lopende afspraak (anders 404)."""
    # audit: geen gebruikersactie - een modal openen is lezen; opslaan logt in de service
    tenant = request.tenant  # type: ignore[attr-defined]
    schedule = get_object_or_404(
        OrderSchedule.objects.for_tenant(tenant).select_related(
            "customer", "template", "template__pickup_location"
        ),
        pk=pk,
        is_active=True,
    )
    context = {"schedule": schedule, "formulier": wijzig_formulier(schedule)}
    return render(request, "recurring_orders/partials/_wijzig_modal.html", context)
