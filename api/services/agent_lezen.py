"""Leesroutes van de agent-ingang (ADR-0018, scope ``bestellingen.lezen``).

De output is een expliciete allowlist: wat hier niet staat, gaat nooit naar een AI-assistent.
Geen telefoon of e-mail. Vrije tekst van klanten staat apart onder ``klanttekst`` en is
ingekort; de AI-assistent moet die als onbetrouwbare invoer behandelen (D2).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db.models import Q

from orders.models import Order
from orders.services.order_zoeken import filter_op_zoekterm
from pricing.services import resolve_price
from products.models import PriceCategory, Product

if TYPE_CHECKING:
    from core.models import Tenant

MAX_RESULTATEN = 20
MAX_KLANTTEKST = 500
_CENT = Decimal("0.01")


def _kort(tekst: str | None) -> str:
    return (tekst or "").strip()[:MAX_KLANTTEKST]


def zoek_bestellingen(
    tenant: Tenant, *, tekst: str = "", van: date | None = None, tot: date | None = None
) -> list[dict[str, Any]]:
    """Hooguit 20 bestellingen van ``tenant`` op nummer, naam, e-mail of telefoon, binnen het datumvenster.

    Datum = afhaal- of bezorgdatum. Vast aantal queries, los van het aantal resultaten.
    """
    qs = Order.objects.for_tenant(tenant).select_related("customer")
    qs = filter_op_zoekterm(qs, tekst)
    if van is not None:
        qs = qs.filter(Q(pickup_date__gte=van) | Q(delivery_date__gte=van))
    if tot is not None:
        qs = qs.filter(Q(pickup_date__lte=tot) | Q(delivery_date__lte=tot))
    orders = list(qs.order_by("-pickup_date", "-delivery_date", "-pk")[:MAX_RESULTATEN])
    return [_kop(o) for o in orders]


def lees_bestelling(tenant: Tenant, bestelnummer: str) -> dict[str, Any] | None:
    """Eén bestelling met regels, of ``None`` als hij niet bij ``tenant`` hoort."""
    order = (
        Order.objects.for_tenant(tenant)
        .select_related("customer")
        .prefetch_related("lines__product")
        .filter(order_number=bestelnummer)
        .first()
    )
    if order is None:
        return None
    adres = ", ".join(
        deel
        for deel in (
            (order.shipping_address_1 or "").strip(),
            (order.shipping_address_2 or "").strip(),
            (order.shipping_postcode or "").strip(),
            (order.shipping_city or "").strip(),
        )
        if deel
    )
    return {
        **_kop(order),
        "regels": [
            {
                "regel_id": regel.pk,
                "product_id": regel.product_id,
                "naam": regel.product.name if regel.product else (regel.line_description or ""),
                "aantal": regel.quantity,
                "stukprijs_incl": str(regel.unit_price_incl_vat.quantize(_CENT)),
                "totaal_incl": str(regel.display_total_incl_vat.quantize(_CENT)),
            }
            for regel in order.lines.all()
        ],
        "klanttekst": {"opmerking": _kort(order.notes), "adres": _kort(adres)},
    }


def zoek_producten(
    tenant: Tenant, *, tekst: str = "", bestelnummer: str = ""
) -> list[dict[str, Any]]:
    """Hooguit 20 bestelbare producten met prijs in de prijsgroep van de klant van de bestelling.

    Zonder bestelling: de standaard-prijsgroep. Zelfde filter als de productkiezer in de
    backoffice: actief, niet gearchiveerd, hoofdproduct, geen verzendregel, met SKU.
    """
    categorie: PriceCategory | None = None
    if bestelnummer:
        order = (
            Order.objects.for_tenant(tenant)
            .select_related("customer__price_category")
            .filter(order_number=bestelnummer)
            .first()
        )
        categorie = order.customer.price_category if order and order.customer else None
    if categorie is None:
        categorie = PriceCategory.objects.for_tenant(tenant).filter(is_default=True).first()
    qs = (
        Product.objects.for_tenant(tenant)
        .filter(is_active=True, is_archived=False, parent__isnull=True, is_shipping_fee=False)
        .exclude(sku__isnull=True)
        .exclude(sku="")
    )
    if categorie is not None:
        qs = qs.filter(prices__category=categorie, prices__is_available=True).distinct()
    if tekst:
        qs = qs.filter(Q(sku__icontains=tekst) | Q(name__icontains=tekst))
    resultaat = []
    for product in qs.order_by("name")[:MAX_RESULTATEN]:
        prijs = resolve_price(product, categorie) if categorie else None
        resultaat.append(
            {
                "product_id": product.pk,
                "naam": product.name,
                "sku": product.sku or "",
                "prijs": str(prijs) if prijs is not None else None,
            }
        )
    return resultaat


def _kop(order: Order) -> dict[str, Any]:
    datum = order.fulfilment_date
    return {
        "id": order.pk,
        "bestelnummer": order.order_number,
        "klant": order.customer.name if order.customer else (order.billing_name or ""),
        "bedrijf": order.billing_company or "",
        "soort": order.fulfilment_type,
        "datum": datum.isoformat() if datum else None,
        "status": order.status,
        "status_label": order.get_status_display(),
        "totaal_incl": str(order.total),
    }
