"""De extra uit de productiematrix opslaan (winkelvoorraad, ``StockProduction``).

Een plek voor beide schrijfpaden (de dag-API van de matrix en het oude
``stock/save/``-endpoint). Sinds de extra meetelt in de dag-, week- en
periodelimiet (``docs/features/productie-quickview.md``) bepaalt hij wat de
webshop nog verkoopt; elke wijziging komt daarom in het activiteitenlog.
"""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

from django.db import transaction

from core.services.activity_log import log_activity
from production.models import StockProduction
from production.services.bereide_stand import winkel_na_vastleggen, zet_winkel_na_vastleggen
from products.models import Product

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant


def zet_extra(
    tenant: Tenant,
    production_date: datetime.date,
    aantallen: dict[int, int],
    actor: AbstractBaseUser | AnonymousUser | None,
    *,
    request: HttpRequest | None = None,
    notitie: str | None = None,
) -> set[int]:
    """Zet de extra per product op matrix-dag *production_date*.

    Contract:
    * *aantallen* is ``{product_id: aantal}``; 0 of minder verwijdert de rij.
    * Fail-closed: hoort een product niet bij *tenant*, dan ``ValueError`` en
      wordt er niets geschreven of gelogd.
    * Alleen een echte wijziging logt ``stock_production_updated`` (oud -> nieuw
      per product); dezelfde waarde nog eens opslaan (debounce, de matrix stuurt
      steeds de hele dag) schrijft en logt niets.
    * *notitie* None laat de bestaande notitie staan.
    * Geen bovengrens: extra boven de limiet mag (besluit 4 in het plan).
    * Ligt het deeg van de dag vast (winkelpot), dan is de oude waarde wat de
      baklijst toont (totaal min besteld) en schuift de vastgelegde stand mee met
      het verschil. Dezelfde waarde nog eens sturen verandert dus niets.

    Geeft de product-ids terug waarvoor een nieuwe rij is aangemaakt.
    """
    producten = {p.pk: p for p in Product.objects.for_tenant(tenant).filter(pk__in=list(aantallen))}
    if len(producten) != len(aantallen):
        raise ValueError("Onbekend product voor deze bakkerij.")
    bestaand = {
        sp.product_id: sp
        for sp in StockProduction.objects.for_tenant(tenant).filter(
            production_date=production_date, product_id__in=list(aantallen)
        )
    }
    aangemaakt: set[int] = set()
    with transaction.atomic():
        # Ligt het deeg van deze dag vast (winkelpot), dan is de extra wat de
        # baklijst toont: totaal min besteld. None = niet vast, alles als voorheen.
        vast = winkel_na_vastleggen(tenant, production_date, list(producten.values()))
        for product_id, aantal in aantallen.items():
            rij = bestaand.get(product_id)
            oud = rij.quantity if rij else 0
            if vast is not None and product_id in vast:
                oud = vast[product_id]
            nieuw = max(0, aantal)
            if nieuw == oud and (notitie is None or rij is None or rij.note == notitie):
                continue
            if _schrijf(tenant, producten[product_id], production_date, rij, nieuw, notitie):
                aangemaakt.add(product_id)
            if vast is not None and nieuw != oud:
                zet_winkel_na_vastleggen(
                    tenant, producten[product_id], production_date, vast.get(product_id), nieuw
                )
            if nieuw != oud:
                log_activity(
                    tenant=tenant,
                    actor=actor,
                    action="stock_production_updated",
                    target_type="product",
                    target_id=product_id,
                    target_label=f"{producten[product_id].name} ({production_date.isoformat()})",
                    changes={"quantity": {"old": oud, "new": nieuw}},
                    request=request,
                )
    return aangemaakt


def _schrijf(
    tenant: Tenant,
    product: Product,
    production_date: datetime.date,
    rij: StockProduction | None,
    nieuw: int,
    notitie: str | None,
) -> bool:
    """Een rij bijwerken, aanmaken of (bij 0) verwijderen; True = aangemaakt."""
    # audit: geen gebruikersactie - interne stap van zet_extra, die logt.
    if nieuw == 0:
        if rij is not None:
            rij.delete()
        return False
    if rij is None:
        StockProduction.objects.create(
            tenant=tenant,
            product=product,
            production_date=production_date,
            quantity=nieuw,
            note=notitie or "",
        )
        return True
    rij.quantity = nieuw
    if notitie is not None:
        rij.note = notitie
    rij.save(update_fields=["quantity", "note", "updated_at"])
    return False
