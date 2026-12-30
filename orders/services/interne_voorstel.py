"""Na de markt: wat over was per interne bestelling, en het voorstel voor volgende week.

Voorstel voor een eigen verkooppunt op *datum* = per product wat het punt precies
een week eerder intern bestelde, min wat daarvan over was (behalve als dat alleen
als derving is ingevuld); nooit negatief. Twee
queries: de bestelde aantallen en de retouren, elk één aggregatie.
Zie docs/features/eigen-verkooppunten.md.
"""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import Sum

from core.services.activity_log import log_activity
from orders.models import InterneRetour, Order, OrderCreatedVia, OrderLine

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

    from core.models import Tenant
    from orders.models import PickupLocation

# Een bestelling in deze staat is er niet (meer): telt niet mee in het voorstel.
_NIET_GELEVERD = ("cancelled", "refunded", "failed")


def voorstel_voor(punt: PickupLocation, datum: datetime.date) -> dict[int, int]:
    """Per product-id het voorgestelde aantal voor *punt* op *datum*; leeg als er niets is."""
    vorige_week = datum - datetime.timedelta(days=7)
    orders = {
        "tenant_id": punt.tenant_id,
        "created_via": OrderCreatedVia.INTERN,
        "pickup_location": punt,
        "pickup_date": vorige_week,
    }
    besteld = (
        OrderLine.objects.filter(
            product__isnull=False, **{f"order__{k}": v for k, v in orders.items()}
        )
        .exclude(order__status__in=_NIET_GELEVERD)
        .values("product_id")
        .annotate(aantal=Sum("quantity"))
    )
    voorstel = {r["product_id"]: int(r["aantal"]) for r in besteld}
    if not voorstel:
        return {}
    retour = (
        InterneRetour.objects.filter(
            tenant_id=punt.tenant_id, product_id__in=voorstel, verkleint_voorstel=True
        )
        .filter(**{f"order__{k}": v for k, v in orders.items()})
        .exclude(order__status__in=_NIET_GELEVERD)
        .values("product_id")
        .annotate(aantal=Sum("aantal"))
    )
    for r in retour:
        voorstel[r["product_id"]] -= int(r["aantal"])
    return {pid: n for pid, n in voorstel.items() if n > 0}


def ruimte_voor(
    tenant: Tenant, datum: datetime.date, product_ids: list[int]
) -> dict[int, dict[str, int | bool | str | None]]:
    """Per product hoeveel er op *datum* nog bij kan, en waarom het eindigt.

    ``nog``: wat er nog past (``None`` = geen limiet), uit dezelfde bulk-berekening
    als de webshop, dus met de bereid-laag zodra het deeg vastligt. ``deeg_vast``:
    het deeg voor die dag ligt al vast (wat er dan niet past bakt de bakker zelf
    bij). ``deegpot``: de grens komt uit een deegpot en niet uit een gewoon maximum.
    Producten van een andere bakkerij vallen weg.
    """
    from products.models import Product
    from products.services.availability import get_bulk_availability
    from products.services.prepared_layer import bulk_prepared_layers

    producten = list(Product.objects.for_tenant(tenant).filter(pk__in=product_ids))
    if not producten:
        return {}
    info = get_bulk_availability([p.pk for p in producten], datum, tenant)
    vast = bulk_prepared_layers(producten, datum, tenant)
    uit: dict[int, dict[str, int | bool | str | None]] = {}
    for product in producten:
        i = info.get(product.pk)
        uit[product.pk] = {
            "nog": None if i is None else i.available,
            "deeg_vast": product.pk in vast,
            "deegpot": i is not None and i.pool_id is not None,
            "naam": product.name,
        }
    return uit


def sla_retour_op(
    order: Order,
    regels: dict[int, int],
    *,
    tenant: Tenant,
    user: AbstractBaseUser | AnonymousUser | None,
    verkleint_voorstel: bool = True,
) -> None:
    """Bewaar per product hoeveel er van interne bestelling *order* over was.

    ``verkleint_voorstel=False``: alleen derving, het voorstel voor volgende week
    blijft het hele aantal.

    Alles of niets: één foute regel (ander product, negatief, meer dan geleverd)
    geeft ``ValueError`` en er wordt niets opgeslagen. Een tweede keer opslaan
    overschrijft het aantal. Alleen interne bestellingen van *tenant*.
    """
    if order.tenant_id != tenant.pk:
        raise ValueError("Bestelling hoort niet bij deze bakkerij.")
    if order.created_via != OrderCreatedVia.INTERN:
        raise ValueError("Alleen bij een interne bestelling kan iets over zijn.")
    geleverd = {
        r["product_id"]: int(r["aantal"])
        for r in order.lines.filter(product__isnull=False)
        .values("product_id")
        .annotate(aantal=Sum("quantity"))
    }
    for product_id, aantal in regels.items():
        if product_id not in geleverd:
            raise ValueError("Product zit niet in deze bestelling.")
        if aantal < 0 or aantal > geleverd[product_id]:
            raise ValueError("Over kan niet meer zijn dan er geleverd is.")
    echte_user = user if user is not None and user.is_authenticated else None
    with transaction.atomic():
        for product_id, aantal in regels.items():
            InterneRetour.objects.update_or_create(
                tenant=tenant,
                order=order,
                product_id=product_id,
                defaults={
                    "aantal": aantal,
                    "verkleint_voorstel": verkleint_voorstel,
                    "created_by": echte_user,
                },
            )
        log_activity(
            tenant=tenant,
            actor=user,
            action="interne_retour_opgeslagen",
            target_type="order",
            target_id=order.pk,
            target_label=order.order_number or "",
            changes={
                "retour": {str(pid): n for pid, n in regels.items()},
                "verkleint_voorstel": verkleint_voorstel,
            },
        )
