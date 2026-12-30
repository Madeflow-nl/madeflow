"""Meest-verkochte categorieën voor de kassa-quick-knoppen (A4).

De kassa toont de drukste categorieën als directe knoppen op het verkoopscherm.
"Drukst" = meeste verkochte stuks over een recent venster (default 8 weken),
afgeleid uit afgeronde orders. Bewust **gecachet** (Redis, 24u per tenant) zodat
het verkoopscherm snel laadt: geen zware aggregatie bij elke schermlaad, maar één
keer per dag (self-healing bij cache-miss). Een product in meerdere categorieën
telt in elke categorie mee; dat is prima voor "welke groep sla ik vaak aan".

Later komt hierbovenop een instelbare override (de bakker pint zelf categorieën);
die is dan leidend boven deze automaat.
"""

from __future__ import annotations

from datetime import timedelta

from django.core.cache import cache
from django.db.models import Sum
from django.utils import timezone

from core.constants import ORDER_STATUS_COMPLETED
from core.models import Tenant
from orders.models.order_line import OrderLine

_CACHE_KEY = "kassa:top_categories:{tenant_id}:{limit}:{weeks}"
_CACHE_TTL_SECONDS = 60 * 60 * 24  # 24 uur; de ranglijst hoeft niet live te zijn.
_DEFAULT_LIMIT = 5
_DEFAULT_WEEKS = 8


def top_selling_category_slugs(
    tenant: Tenant,
    *,
    limit: int = _DEFAULT_LIMIT,
    weeks: int = _DEFAULT_WEEKS,
    use_cache: bool = True,
) -> list[str]:
    """De slugs van de ``limit`` meest-verkochte categorieën over de laatste ``weeks``.

    Telt verkochte stuks (``OrderLine.quantity``) per categorie uit afgeronde orders,
    gesorteerd aflopend. Tenant-gescoopt via ``order__tenant``. Gecachet per
    (tenant, limit, weeks); ``use_cache=False`` omzeilt de cache (tests / geforceerde
    herberekening). Lege lijst als er nog niks verkocht is (de UI verbergt dan de rij).
    """
    key = _CACHE_KEY.format(tenant_id=tenant.id, limit=limit, weeks=weeks)
    if use_cache:
        cached: list[str] | None = cache.get(key)
        if cached is not None:
            return cached

    since = timezone.localdate() - timedelta(weeks=weeks)
    rows = (
        OrderLine.objects.filter(
            order__tenant=tenant,
            order__status=ORDER_STATUS_COMPLETED,
            order__production_date__gte=since,
            product__categories__isnull=False,
        )
        .values("product__categories__slug")
        .annotate(units=Sum("quantity"))
        .order_by("-units")[:limit]
    )
    slugs = [row["product__categories__slug"] for row in rows]

    cache.set(key, slugs, _CACHE_TTL_SECONDS)
    return slugs
