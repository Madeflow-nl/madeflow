"""Verwijderen vanaf de bestelpagina van de eigen bakkerij."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from core.language_profiles import get_request_staff
from core.mixins import role_required
from core.models import TenantStaff
from orders.forms_order_delete import BestellingVerwijderForm
from orders.models import Order
from orders.services.order_delete import mag_weg, regels_voor, verwijder


def _eigenaar(request: HttpRequest) -> TenantStaff | None:
    if getattr(request, "urlconf", None) != "bakery_backoffice.urls":
        return None
    staff = get_request_staff(request)
    return staff if staff and staff.role == TenantStaff.ROLE_OWNER else None


def kan_bestelling_verwijderen(request: HttpRequest, order: Order) -> bool:
    eigenaar = _eigenaar(request)
    return eigenaar is not None and mag_weg(order, tenant=eigenaar.tenant)[0]


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_http_methods(["GET", "POST"])
def bestelling_verwijderen(request: HttpRequest, order_id: int) -> HttpResponse:
    eigenaar = _eigenaar(request)
    if eigenaar is None:
        raise PermissionDenied
    tenant = eigenaar.tenant
    order = get_object_or_404(regels_voor(tenant), pk=order_id)
    if not mag_weg(order, tenant=tenant)[0]:
        messages.error(request, _("Deze bestelling kan niet meer worden verwijderd."))
        return redirect("orders:detail", order_id=order_id)

    if request.method == "POST":
        form = BestellingVerwijderForm(request.POST)
        if form.is_valid():
            try:
                nummer = verwijder(order, tenant=tenant, eigenaar=eigenaar)
            except ValueError:
                messages.error(request, _("Deze bestelling kan niet meer worden verwijderd."))
                return redirect("orders:detail", order_id=order_id)
            messages.success(
                request, _("Bestelling %(nummer)s is verwijderd.") % {"nummer": nummer}
            )
            return redirect("orders:list")
    return render(request, "orders/bestelling_verwijderen.html", {"order": order})
