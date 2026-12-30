"""Na de markt: per interne bestelling invullen wat er over was.

GET/POST /orders/<id>/over/ toont per product "{n} mee" met een teller voor wat
terugkwam en slaat op via ``sla_retour_op``. Daarna staat er hoeveel derving dat
is en wat het voorstel voor dezelfde dag volgende week wordt. Alleen interne
bestellingen van de eigen bakkerij; anders 404.

GET /orders/over/?datum=&punt= (vanuit het dagpaneel) gaat naar de interne
bestelling van dat punt op die bakdag.
"""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import QuerySet, Sum
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from core.mixins import role_required
from core.models import TenantStaff
from orders.forms_interne_over import InterneOverForm, OverRegel
from orders.models import Order, OrderCreatedVia
from orders.services.interne_voorstel import sla_retour_op, voorstel_voor

if TYPE_CHECKING:
    from core.models import Tenant


def _interne_orders(tenant: Tenant) -> QuerySet[Order]:
    qs: QuerySet[Order] = (
        Order.objects.for_tenant(tenant)
        .filter(created_via=OrderCreatedVia.INTERN)
        .exclude(status="cancelled")
        .select_related("pickup_location")
    )
    return qs


def _regels(order: Order) -> list[OverRegel]:
    """Per product wat er mee ging (opgeteld over de regels) en wat er al over staat."""
    over = {r.product_id: r.aantal for r in order.interne_retouren.all()}
    mee = (
        order.lines.filter(product__isnull=False)
        .values("product_id", "product__name")
        .annotate(aantal=Sum("quantity"))
        .order_by("product__name")
    )
    return [
        OverRegel(
            product_id=r["product_id"],
            naam=r["product__name"],
            mee=int(r["aantal"]),
            over=over.get(r["product_id"], 0),
        )
        for r in mee
    ]


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET", "POST"])
def interne_over(request: HttpRequest, order_id: int) -> HttpResponse:
    """Invullen wat er van één interne bestelling over was."""
    tenant: Tenant = request.tenant  # type: ignore[attr-defined]
    order = get_object_or_404(_interne_orders(tenant), pk=order_id)
    regels = _regels(order)
    houden = order.interne_retouren.filter(verkleint_voorstel=False).exists()
    form = InterneOverForm(request.POST or None, regels=regels, voorstel_houden=houden)
    if request.method == "POST" and form.is_valid():
        try:
            sla_retour_op(
                order,
                form.aantallen(),
                tenant=tenant,
                user=request.user,
                verkleint_voorstel=not form.cleaned_data["voorstel_houden"],
            )
        except ValueError as fout:
            messages.error(request, str(fout))
        else:
            return redirect("orders:interne_over", order_id=order.pk)

    opgeslagen = order.interne_retouren.exists()
    volgende_week = order.pickup_date + datetime.timedelta(days=7) if order.pickup_date else None
    voorstel = (
        sum(voorstel_voor(order.pickup_location, volgende_week).values())
        if opgeslagen and order.pickup_location and volgende_week
        else None
    )
    andere = (
        _interne_orders(tenant)
        .filter(pickup_location=order.pickup_location, pickup_date=order.pickup_date)
        .exclude(pk=order.pk)
        .order_by("pk")
    )
    return render(
        request,
        "orders/interne_over.html",
        {
            "order": order,
            "form": form,
            "rijen": [(r, form[r.veld]) for r in regels],
            "opgeslagen": opgeslagen,
            "derving": sum(r.over for r in regels),
            "volgende_week": volgende_week,
            "voorstel": voorstel,
            "houden": houden,
            "andere": andere,
        },
    )


class _DagForm(forms.Form):
    datum = forms.DateField(input_formats=["%Y-%m-%d"])
    punt = forms.CharField(max_length=200)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def interne_over_dag(request: HttpRequest) -> HttpResponse:
    """Vanuit het dagpaneel: naar de (eerste) interne bestelling van het punt op die dag."""
    tenant: Tenant = request.tenant  # type: ignore[attr-defined]
    form = _DagForm(request.GET)
    if not form.is_valid():
        raise Http404
    order = (
        _interne_orders(tenant)
        .filter(
            pickup_location__name=form.cleaned_data["punt"],
            pickup_date=form.cleaned_data["datum"],
        )
        .order_by("pk")
        .first()
    )
    if order is None:
        raise Http404
    return redirect("orders:interne_over", order_id=order.pk)
