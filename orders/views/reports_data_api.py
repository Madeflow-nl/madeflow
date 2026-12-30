"""Rapportage data-API endpoints: omzet per product/groep + debiteuren-aging."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django import forms
from django.contrib.auth.decorators import login_required
from django.db.models import Case, DecimalField, OuterRef, Subquery, Sum, When
from django.db.models.functions import Coalesce
from django.http import HttpRequest, JsonResponse
from django.utils import timezone
from django.utils.translation import gettext as _

from core.mixins import role_required
from core.models import TenantStaff
from orders.models import Invoice, Order
from orders.services.rapportage_brutowinst import brutowinst, kostprijzen, regel_winst

from .reports_page import _get_date_range, _rapport_qs

TWO_PLACES = Decimal("0.01")


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def reports_product_api(request: HttpRequest) -> JsonResponse:
    """Return revenue per product as JSON for the given period."""
    tenant = request.tenant  # type: ignore[attr-defined]
    period = request.GET.get("period", "week")
    offset = int(request.GET.get("offset", "0"))
    date_from, date_to = _get_date_range(period, offset)

    qs = _rapport_qs(request, tenant, date_from, date_to)

    rows: list[dict[str, Any]] = list(
        qs.values("product__id", "product__name")
        .annotate(
            quantity=Sum("quantity"),
            revenue_excl=Sum("total_price"),
            tax=Coalesce(Sum("total_tax"), Decimal("0.00")),
        )
        .annotate(
            revenue_incl=Sum("total_price") + Coalesce(Sum("total_tax"), Decimal("0.00")),
        )
        .order_by("-revenue_incl")
    )

    # Total revenue for percentage column (without grouping, avoids M2M issues)
    total_agg = qs.aggregate(
        total_revenue_incl=Coalesce(
            Sum("total_price") + Coalesce(Sum("total_tax"), Decimal("0.00")),
            Decimal("0.00"),
        ),
    )
    total_revenue_incl = Decimal(total_agg["total_revenue_incl"]).quantize(TWO_PLACES)

    # Brutowinst per product: omzet min grondstofkosten volgens het recept (fail-closed).
    kost = kostprijzen(tenant, (r["product__id"] for r in rows))
    items = []
    for r in rows:
        rij = {
            "product_id": r["product__id"],
            "quantity": r["quantity"],
            "revenue_excl": r["revenue_excl"],
        }
        items.append(
            {
                "product_id": r["product__id"],
                "product_name": r["product__name"],
                "quantity": r["quantity"],
                "revenue_excl": str(Decimal(r["revenue_excl"]).quantize(TWO_PLACES)),
                "revenue_incl": str(Decimal(r["revenue_incl"]).quantize(TWO_PLACES)),
                "tax": str(Decimal(r["tax"]).quantize(TWO_PLACES)),
                **regel_winst(rij, kost),
            }
        )
    totaal_winst = brutowinst(
        (
            {
                "product_id": r["product__id"],
                "quantity": r["quantity"],
                "revenue_excl": r["revenue_excl"],
            }
            for r in rows
        ),
        kost,
    )

    return JsonResponse(
        {
            "items": items,
            "date_from": date_from.isoformat(),
            "date_to": date_to.isoformat(),
            "total_revenue_incl": str(total_revenue_incl),
            **totaal_winst.als_json(),
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def reports_category_api(request: HttpRequest) -> JsonResponse:
    """Return revenue per product category as JSON. M2M duplication is expected."""
    tenant = request.tenant  # type: ignore[attr-defined]
    period = request.GET.get("period", "week")
    offset = int(request.GET.get("offset", "0"))
    date_from, date_to = _get_date_range(period, offset)

    qs = _rapport_qs(request, tenant, date_from, date_to)

    rows: list[dict[str, Any]] = list(
        qs.values(
            "product__categories__id",
            "product__categories__name",
        )
        .annotate(
            quantity=Sum("quantity"),
            revenue_excl=Sum("total_price"),
            tax=Coalesce(Sum("total_tax"), Decimal("0.00")),
        )
        .annotate(
            revenue_incl=Sum("total_price") + Coalesce(Sum("total_tax"), Decimal("0.00")),
        )
        .order_by("-revenue_incl")
    )

    # Total revenue for percentage column (without grouping)
    total_agg = qs.aggregate(
        total_revenue_incl=Coalesce(
            Sum("total_price") + Coalesce(Sum("total_tax"), Decimal("0.00")),
            Decimal("0.00"),
        ),
    )
    total_revenue_incl = Decimal(total_agg["total_revenue_incl"]).quantize(TWO_PLACES)

    # Brutowinst per groep: per (groep, product) de grondstofkosten, opgeteld per groep.
    per_groep: dict[Any, list[dict[str, Any]]] = {}
    for r in qs.values("product__categories__id", "product_id").annotate(
        quantity=Sum("quantity"), revenue_excl=Sum("total_price")
    ):
        per_groep.setdefault(r["product__categories__id"], []).append(r)
    kost = kostprijzen(tenant, (r["product_id"] for g in per_groep.values() for r in g))

    items = [
        {
            "category_id": r["product__categories__id"],
            "category_name": r["product__categories__name"] or _("Zonder groep"),
            "quantity": r["quantity"],
            "revenue_excl": str(Decimal(r["revenue_excl"]).quantize(TWO_PLACES)),
            "revenue_incl": str(Decimal(r["revenue_incl"]).quantize(TWO_PLACES)),
            "tax": str(Decimal(r["tax"]).quantize(TWO_PLACES)),
            **_groep_winst(per_groep.get(r["product__categories__id"], []), kost),
        }
        for r in rows
    ]

    return JsonResponse(
        {
            "items": items,
            "date_from": date_from.isoformat(),
            "date_to": date_to.isoformat(),
            "total_revenue_incl": str(total_revenue_incl),
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def reports_debtors_api(request: HttpRequest) -> JsonResponse:
    """Return debtor aging per customer. Not affected by period or filters."""
    tenant = request.tenant  # type: ignore[attr-defined]
    today = timezone.localdate()
    d30 = today - timedelta(days=30)
    d60 = today - timedelta(days=60)
    d90 = today - timedelta(days=90)

    # Subquery to get customer from first linked order (avoids M2O duplication)
    first_order_customer = Subquery(
        # tenant-unscoped: correlated subquery op tenant-gescoopte Invoice
        Order.objects.filter(invoice=OuterRef("pk"))
        .order_by("id")
        .values("customer_id")[:1]
    )
    first_order_customer_name = Subquery(
        # tenant-unscoped: correlated subquery op tenant-gescoopte Invoice
        Order.objects.filter(invoice=OuterRef("pk"))
        .order_by("id")
        .values("customer__name")[:1]
    )

    rows: list[dict[str, Any]] = list(
        Invoice.objects.filter(tenant=tenant, is_paid=False, is_credit_note=False)
        .annotate(
            cust_id=first_order_customer,
            cust_name=first_order_customer_name,
        )
        .values("cust_id", "cust_name")
        .annotate(
            total=Coalesce(Sum("total_incl_vat"), Decimal("0.00")),
            bucket_0_30=Coalesce(
                Sum(
                    Case(
                        When(invoice_date__gte=d30, then="total_incl_vat"),
                        default=Decimal("0"),
                        output_field=DecimalField(),
                    )
                ),
                Decimal("0.00"),
            ),
            bucket_31_60=Coalesce(
                Sum(
                    Case(
                        When(
                            invoice_date__lt=d30,
                            invoice_date__gte=d60,
                            then="total_incl_vat",
                        ),
                        default=Decimal("0"),
                        output_field=DecimalField(),
                    )
                ),
                Decimal("0.00"),
            ),
            bucket_61_90=Coalesce(
                Sum(
                    Case(
                        When(
                            invoice_date__lt=d60,
                            invoice_date__gte=d90,
                            then="total_incl_vat",
                        ),
                        default=Decimal("0"),
                        output_field=DecimalField(),
                    )
                ),
                Decimal("0.00"),
            ),
            bucket_90_plus=Coalesce(
                Sum(
                    Case(
                        When(invoice_date__lt=d90, then="total_incl_vat"),
                        default=Decimal("0"),
                        output_field=DecimalField(),
                    )
                ),
                Decimal("0.00"),
            ),
        )
        .order_by("-total")
    )

    items = [
        {
            "customer_id": r["cust_id"],
            "customer_name": r["cust_name"] or "Onbekend",
            "total": str(Decimal(r["total"]).quantize(TWO_PLACES)),
            "bucket_0_30": str(Decimal(r["bucket_0_30"]).quantize(TWO_PLACES)),
            "bucket_31_60": str(Decimal(r["bucket_31_60"]).quantize(TWO_PLACES)),
            "bucket_61_90": str(Decimal(r["bucket_61_90"]).quantize(TWO_PLACES)),
            "bucket_90_plus": str(Decimal(r["bucket_90_plus"]).quantize(TWO_PLACES)),
        }
        for r in rows
    ]

    return JsonResponse({"items": items})


class KeuzelijstRapportForm(forms.Form):
    """Invoer van het rapport per keuzelijst: lijst, periode en verschuiving."""

    lijst = forms.IntegerField(min_value=1, required=False)
    period = forms.ChoiceField(
        choices=[(p, p) for p in ("day", "week", "month", "quarter", "year")],
        required=False,
    )
    offset = forms.IntegerField(min_value=-120, max_value=0, required=False)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def reports_keuzelijst_api(request: HttpRequest) -> JsonResponse:
    """Rapport per keuzelijst (ADR-0025): keuzes, som van de getallen, omzet per eenheid."""
    from orders.services.rapport_keuzelijst import rapport_keuzelijst
    from products.models import Keuzelijst

    tenant = request.tenant  # type: ignore[attr-defined]
    form = KeuzelijstRapportForm(request.GET)
    if not form.is_valid():
        return JsonResponse({"detail": _("Ongeldige keuze.")}, status=400)
    lijsten = list(
        Keuzelijst.objects.for_tenant(tenant).order_by("volgorde", "naam").values("id", "naam")
    )
    lijst_id = form.cleaned_data["lijst"] or (lijsten[0]["id"] if lijsten else 0)
    if not lijst_id:
        return JsonResponse({"lijsten": [], "rapport": None})
    date_from, date_to = _get_date_range(
        form.cleaned_data["period"] or "week", form.cleaned_data["offset"] or 0
    )
    try:
        rapport = rapport_keuzelijst(tenant, lijst_id, date_from, date_to)
    except Keuzelijst.DoesNotExist:
        return JsonResponse({"detail": _("Keuzelijst niet gevonden.")}, status=404)
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)
    per_eenheid = rapport.omzet_per_eenheid
    return JsonResponse(
        {
            "lijsten": lijsten,
            "rapport": {
                "lijst_id": lijst_id,
                "lijst": rapport.lijst,
                "date_from": date_from.isoformat(),
                "date_to": date_to.isoformat(),
                "rijen": [
                    {"naam": r.naam, "aantal": r.aantal, "getal_som": r.getal_som}
                    for r in rapport.rijen
                ],
                "som_getallen": rapport.som_getallen,
                "bestellingen": rapport.bestellingen,
                "omzet": str(rapport.omzet),
                "omzet_per_eenheid": str(per_eenheid) if per_eenheid is not None else None,
            },
        }
    )


def _groep_winst(rijen: list[dict[str, Any]], kost: dict[int, Decimal | None]) -> dict[str, Any]:
    """Brutowinst en marge van een productgroep, of leeg als geen product een kostprijs heeft."""
    b = brutowinst(rijen, kost)
    if b.omzet_met_kostprijs <= 0 and b.kosten <= 0:
        return {"gross_profit": None, "gross_margin_pct": None}
    return {
        "gross_profit": str(b.winst.quantize(TWO_PLACES)),
        "gross_margin_pct": str(b.marge_procent) if b.marge_procent is not None else None,
    }
