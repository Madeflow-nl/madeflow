"""Klant-veilige vorm van een cap-weigering, voor de webshop.

De backoffice-vorm (``capacity_problems_payload``) noemt bij een pot-tekort de
interne potnaam en alleen het eerste product uit die pot: goed voor de bakker,
die weet welke bak hij groter moet maken, maar onleesbaar voor een klant. Deze
vorm noemt per probleem de producten uit het mandje van DIT verzoek, wat er op
die dag nog kan, en nooit een potnaam of kilo's. Zie
``docs/features/uitverkocht-duidelijk.md``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from orders.services.capacity_error import CapacityProblem, klant_problemen
from products.services.stock_layer import weergavenaam

if TYPE_CHECKING:
    from core.models import Tenant
    from products.models import Product

SOORT_OP = "op"
SOORT_DEELS = "deels"
SOORT_SAMEN = "samen"
SOORT_ALGEMEEN = "algemeen"


def _mandje_producten(regels: Iterable[Mapping[str, Any]], tenant: Tenant) -> list[Product]:
    """De producten uit het mandje, in mandje-volgorde, elk een keer, alleen van deze tenant."""
    from products.models import Product

    ids = list(dict.fromkeys(r["product_id"] for r in regels if r.get("product_id") is not None))
    per_pk = {
        p.pk: p
        for p in Product.objects.for_tenant(tenant).filter(pk__in=ids).select_related("parent")
    }
    return [per_pk[pk] for pk in ids if pk in per_pk]


def _pot_leden(
    producten: Sequence[Product], pool_ids: set[int], tenant: Tenant
) -> dict[int, set[int]]:
    """Per pot de capacity-roots uit het mandje die er actief lid van zijn."""
    from products.models import DoughPoolMember

    if not pool_ids:
        return {}
    roots = {p.capacity_root.pk for p in producten}
    leden: dict[int, set[int]] = {}
    for root_pk, pool_id in (
        DoughPoolMember.objects.for_tenant(tenant)
        .filter(product_id__in=roots, pool_id__in=pool_ids, pool__is_active=True)
        .values_list("product_id", "pool_id")
    ):
        leden.setdefault(pool_id, set()).add(root_pk)
    return leden


def _geraakt(
    probleem: CapacityProblem, producten: Sequence[Product], pot_leden: dict[int, set[int]]
) -> list[Product]:
    """De mandje-producten die dit probleem raakt."""
    if probleem.pool_id is not None:
        roots = pot_leden.get(probleem.pool_id, set())
        return [p for p in producten if p.capacity_root.pk in roots]
    # Per-root-probleem (de familie samen) of voorraad-probleem (de variant zelf).
    return [
        p
        for p in producten
        if p.pk == probleem.product_id or p.capacity_root.pk == probleem.product_id
    ]


def _soort(probleem: CapacityProblem, geraakt: Sequence[Product]) -> str:
    if not geraakt:
        return SOORT_ALGEMEEN
    if probleem.pool_id is not None:
        return SOORT_SAMEN
    return SOORT_OP if probleem.available == 0 else SOORT_DEELS


def webshop_capacity_payload(
    problems: Sequence[CapacityProblem],
    mandje_regels: Iterable[Mapping[str, Any]],
    tenant: Tenant,
) -> list[dict[str, object]]:
    """Per cap-probleem: welke mandje-producten het raakt en wat er nog kan.

    Contract:
    - Elk probleem levert precies een regel ``{soort, producten, dag, nog, gevraagd}``,
      in de volgorde van ``problems``. ``producten`` is ``[{id, naam}]``.
    - ``soort``: ``samen`` bij een pot-tekort (de producten passen elk wel, samen
      niet), ``op`` als er niets meer kan, ``deels`` als er nog ``nog`` stuks kunnen
      van de ``gevraagd``. ``algemeen`` als het probleem geen mandje-product raakt:
      een generieke regel zonder namen, nooit een crash (de weigering blijft een 400).
    - Namen komen alleen uit ``mandje_regels`` (de gevalideerde regels van dit
      verzoek), opgezocht binnen ``tenant``. Een product-id uit het probleem zelf
      levert nooit een naam op, dus ook nooit die van een andere tenant.
    - Nooit een potnaam of kilo's: die velden van ``CapacityProblem`` worden niet gelezen.
    - Een pot-tekort waarvan elk product ook zelf op is, valt weg (``klant_problemen``):
      "minder kan wel" klopt dan niet, de productregels zeggen het al.

    Query-budget: een query voor de mandje-producten, plus een voor de pot-leden
    als er een pot-tekort bij zit.
    """
    problems = klant_problemen(list(problems))
    producten = _mandje_producten(mandje_regels, tenant)
    pool_ids = {p.pool_id for p in problems if p.pool_id is not None}
    pot_leden = _pot_leden(producten, pool_ids, tenant)
    regels: list[dict[str, object]] = []
    for probleem in problems:
        geraakt = _geraakt(probleem, producten, pot_leden)
        regels.append(
            {
                "soort": _soort(probleem, geraakt),
                "producten": [{"id": p.pk, "naam": weergavenaam(p)} for p in geraakt],
                "dag": probleem.fulfilment_date.isoformat(),
                "nog": probleem.available,
                "gevraagd": probleem.requested,
            }
        )
    return regels
