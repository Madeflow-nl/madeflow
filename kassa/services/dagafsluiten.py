"""Dagafsluiten-flow (kassa): welke producten zijn vandaag relevant voor derving,
en het wegschrijven van de over-aantallen.

De relevante set = producten die vandaag "aan de winkel" waren: verkocht/besteld
voor vandaag (``OrderLine`` op ``production_date``) OF los als winkelvoorraad
ingepland (``StockProduction``). De union dekt ook het product dat wel gebakken
maar niet verkocht is (de ergste derving, die anders nergens zichtbaar wordt).
Het wegschrijven hergebruikt ``set_leftover`` (A2) per product binnen één
transactie; die logt de derving per product.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date as date_cls
from typing import TYPE_CHECKING

from django.db import transaction
from django.utils import timezone

from core.constants import ORDER_STATUS_CANCELLED, ORDER_STATUS_FAILED
from core.models import Tenant
from kassa.models import Leftover
from kassa.services.leftover import set_leftover
from orders.models.order_line import OrderLine
from production.models import StockProduction
from products.models import Product

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser


@dataclass(frozen=True)
class DagafsluitRegel:
    """Eén productregel voor het dagafsluiten-scherm: product + al ingevoerde over-stand."""

    product: Product
    aantal_over: int


def relevant_products_for_day(
    *, tenant: Tenant, on_date: date_cls | None = None
) -> list[DagafsluitRegel]:
    """De producten die vandaag aan de winkel waren, met hun al ingevoerde over-aantal.

    Union van ``OrderLine`` (verkocht/besteld voor vandaag, niet geannuleerd/mislukt)
    en ``StockProduction`` (los ingepland). Tenant-gescoopt, op productnaam gesorteerd,
    voorgevuld met de bestaande ``Leftover`` van vandaag (zo is bewerken idempotent).
    Eén query voor de sales-ids, één voor de productie-ids, één voor de producten,
    één voor de bestaande over-standen.
    """
    # audit: geen gebruikersactie - read-only lijst voor het scherm.
    dag = on_date or timezone.localdate()

    verkocht_ids = (
        OrderLine.objects.filter(
            order__tenant=tenant,
            order__production_date=dag,
            product__isnull=False,
        )
        .exclude(order__status__in=(ORDER_STATUS_CANCELLED, ORDER_STATUS_FAILED))
        .values_list("product_id", flat=True)
    )
    gebakken_ids = StockProduction.objects.filter(tenant=tenant, production_date=dag).values_list(
        "product_id", flat=True
    )

    product_ids = set(verkocht_ids) | set(gebakken_ids)
    if not product_ids:
        return []

    producten = Product.objects.for_tenant(tenant).filter(pk__in=product_ids).order_by("name")
    huidige = {
        rij.product_id: rij.aantal_over
        for rij in Leftover.objects.filter(tenant=tenant, date=dag, product_id__in=product_ids)
    }
    return [DagafsluitRegel(product=p, aantal_over=huidige.get(p.pk, 0)) for p in producten]


def save_dagafsluiten(
    *,
    tenant: Tenant,
    overs: dict[int, int],
    actor: AbstractBaseUser | None,
    on_date: date_cls | None = None,
) -> int:
    """Sla de over-aantallen per product op (idempotent per dag). Retourneert #producten.

    Fail-closed vangnet: alleen producten die vandaag relevant zijn worden geschreven;
    een product-id buiten die set wordt genegeerd (de buitendeur = het form toont enkel
    de relevante set). Hergebruikt ``set_leftover`` (A2) per product binnen één transactie.
    """
    # audit: geen gebruikersactie - orkestreert set_leftover, dat de derving per product logt.
    dag = on_date or timezone.localdate()
    toegestaan = {
        regel.product.pk: regel.product
        for regel in relevant_products_for_day(tenant=tenant, on_date=dag)
    }
    geschreven = 0
    with transaction.atomic():
        for product_id, aantal in overs.items():
            product = toegestaan.get(product_id)
            if product is None:
                continue
            set_leftover(
                tenant=tenant, product=product, aantal_over=aantal, actor=actor, on_date=dag
            )
            geschreven += 1
    return geschreven
