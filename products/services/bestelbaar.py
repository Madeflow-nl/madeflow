"""Welke producten los te bestellen zijn.

Sinds voorraad per variant (28 sep 2026) horen voorraad en prijs bij de variant.
Een hoofdproduct met een actieve variant is NIET los te bestellen als:

- een actieve variant voorraad bijhoudt: een regel op het hoofdproduct zou langs
  die voorraadmuur glippen (het hoofdproduct houdt zelf geen voorraad); of
- het hoofdproduct ``alleen_via_varianten`` heeft (de catalogus-import zet dat):
  zijn prijs is dan de vanaf-prijs voor de kaart, geen verkoopprijs.

Bewust expliciet en smal: een hoofdproduct met gewone varianten (zonder voorraad
en zonder de vlag, zoals "Desem" met "Half" en "Heel") blijft bestelbaar zoals
altijd. Anders legt het toevoegen van een variant ongemerkt elke vaste bestelling
met dat product stil (koude blik 28 sep 2026, tweede ronde).

Elke ingang die een productregel maakt gebruikt dezelfde regel:

- ``create_order`` (``orders/services/order_create.py``, ``_get_product``): in de
  productlookup zelf, via een ``Exists``-annotatie (geen extra query);
- de edit-paden, vaste bestellingen en eenmalige extra's: via
  ``weiger_hoofdproduct_met_varianten`` hieronder.

De voordeur ernaast (``los_in_vaste_bestelling``): voorraad aanzetten op een
variant mag niet zolang het hoofdproduct nog los in een vaste bestelling of een
open extra staat, anders faalt die afspraak bij de volgende generatie.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db.models import Q

from products.models import Product

if TYPE_CHECKING:
    from collections.abc import Iterable

    from core.models import Tenant

HOOFDPRODUCT_NIET_BESTELBAAR = (
    "Kies een variant van '{naam}'; het hoofdproduct zelf is niet te bestellen."
)
HOOFDPRODUCT_IN_VASTE_BESTELLING = (
    "'{naam}' staat nog los in een vaste bestelling of een klaargezette extra. Zet die "
    "eerst om naar een variant; daarna kun je hier voorraad aanzetten."
)


def weiger_hoofdproduct_met_varianten(tenant: Tenant, product_ids: Iterable[int]) -> None:
    """ValueError als een van *product_ids* een niet los te bestellen hoofdproduct is.

    Waarheids-contract: een query, ongeacht het aantal ids, binnen *tenant*. Zie
    de module-docstring voor de regel; een variant telt alleen als hij actief en
    niet gearchiveerd is.
    """
    ids = list(product_ids)
    if not ids:
        return
    naam = (
        Product.objects.for_tenant(tenant)
        .filter(
            # Een filter-aanroep: alle voorwaarden gelden voor DEZELFDE variant.
            Q(variants__houd_voorraad=True) | Q(alleen_via_varianten=True),
            pk__in=ids,
            parent__isnull=True,
            variants__is_active=True,
            variants__is_archived=False,
        )
        .values_list("name", flat=True)
        .first()
    )
    if naam is not None:
        raise ValueError(HOOFDPRODUCT_NIET_BESTELBAAR.format(naam=naam))


def staat_los_in_afspraak(tenant: Tenant, product_id: int) -> bool:
    """Of *product_id* los in een lopende of te bevestigen vaste bestelling of open extra staat."""
    from recurring_orders.models import ScheduleExtraLine, ScheduleTemplateLine

    # Bewust alle regels, ook weekdag-sets: een product in welke set dan ook hoort erbij.
    return (
        ScheduleTemplateLine.objects.filter(
            Q(template__schedules_via_new__is_active=True)
            | Q(template__schedules_via_new__awaiting_confirmation=True),
            product_id=product_id,
            template__tenant=tenant,
        ).exists()
        or ScheduleExtraLine.objects.for_tenant(tenant)
        .filter(product_id=product_id, consumed_at__isnull=True)
        .exists()
    )


def los_in_vaste_bestelling(variant: Product) -> str | None:
    """De melding als het hoofdproduct van *variant* nog los in een vaste afspraak staat.

    None = geen bezwaar (geen variant, of het hoofdproduct staat nergens los).
    Kijkt naar regels van actieve en nog te bevestigen vaste bestellingen en naar
    open extra's.
    """
    if variant.parent_id is None or not staat_los_in_afspraak(variant.tenant, variant.parent_id):
        return None
    naam = variant.parent.name if variant.parent is not None else ""
    return HOOFDPRODUCT_IN_VASTE_BESTELLING.format(naam=naam)
