"""Klantnaam op een bestelling aanpassen (docs/features/bestelling-klantnaam.md).

Alleen HTTP: de regels zitten in ``orders.services.bestelling_klantnaam``. Gewone POST
vanaf de bestelpagina, met redirect terug naar die pagina.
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
from orders.forms_klantnaam import BestellingKlantnaamForm
from orders.models import Order
from orders.services.bestelling_klantnaam import KlantnaamOngeldig, wijzig_bestelling_klantnaam


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_POST
def bestelling_klantnaam(request: HttpRequest, order_id: int) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    order = get_object_or_404(Order.objects.for_tenant(tenant), pk=order_id)
    form = BestellingKlantnaamForm(request.POST, tenant=tenant)
    if not form.is_valid():
        fout = " ".join(str(e) for errs in form.errors.values() for e in errs)
        messages.error(request, _("Naam niet opgeslagen: %(fout)s") % {"fout": fout})
        return redirect("orders:detail", order_id=order.pk)
    try:
        uitkomst = wijzig_bestelling_klantnaam(
            order=order, naam=form.cleaned_data["naam"], actor=request.user, request=request
        )
    except KlantnaamOngeldig as e:
        messages.error(request, _("Naam niet opgeslagen: %(fout)s") % {"fout": str(e)})
        return redirect("orders:detail", order_id=order.pk)
    if uitkomst.factuurnummer:
        messages.success(
            request,
            _("Naam aangepast. Factuur %(nummer)s blijft op naam van %(oud)s.")
            % {"nummer": uitkomst.factuurnummer, "oud": uitkomst.oud or "-"},
        )
    else:
        messages.success(request, _("Naam aangepast."))
    return redirect("orders:detail", order_id=order.pk)
