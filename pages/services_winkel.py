"""Inhoud van het blok "Nieuw in de winkel" op een homepage.

Apart van ``pages/services.py`` zodat dat bestand klein blijft. Leest dezelfde producten als
de uitgelichte producten op de homepage (``winkel_producten``), zodat er één regel is voor wat
een bezoeker ziet en één plek voor de prijs. De categorietegels komen uit
``shop.services.winkelweergave.categorie_tegels`` (dezelfde als op de 404 van de winkel).
"""

from __future__ import annotations

from django.db.models.functions import Lower
from django.utils import timezone

from core.models import Tenant
from products.models import Product
from products.services.thumbnails import thumbnail_url

# Zes past in één rij op de computer en in drie rijen van twee op de telefoon.
AANTAL_NIEUW = 6


def nieuwe_producten(
    tenant: Tenant, aantal: int = AANTAL_NIEUW, namen: list[str] | None = None
) -> list[Product]:
    """De producten voor het blok "Nieuw in de winkel", met ``retail_price`` en ``foto_klein``.

    Waarheids-contract: koos de bakker producten (``namen``, de koppen van de items onder
    het blok), dan precies die, in haar volgorde; hoofdletters maken niet uit en een naam
    die de winkel niet (meer) toont valt weg. Anders eerst de producten die ze als nieuw markeerde
    (``is_new_until`` vandaag of later), nieuwste eerst. Markeerde ze niets, dan de
    nieuwste producten op ``created_at``, zodat het blok niet leeg blijft zolang er
    iets te tonen is. Leeg als de winkel geen zichtbare producten heeft.
    """
    from shop.services.homepage_service import winkel_producten, zet_weergaveprijzen

    basis, default_cat = winkel_producten(tenant)
    if default_cat is None:
        return []
    gekozen = [naam.strip().lower() for naam in namen or [] if naam.strip()]
    if gekozen:
        op_naam: dict[str, Product] = {}
        for kandidaat in basis.annotate(naam_klein=Lower("name")).filter(naam_klein__in=gekozen):
            op_naam.setdefault(kandidaat.naam_klein, kandidaat)
        nieuw: list[Product] = [
            op_naam[naam] for naam in dict.fromkeys(gekozen) if naam in op_naam
        ][:aantal]
    else:
        vandaag = timezone.localdate()
        nieuw = list(basis.filter(is_new_until__gte=vandaag).order_by("-created_at")[:aantal])
        if not nieuw:
            nieuw = list(basis.order_by("-created_at")[:aantal])
    zet_weergaveprijzen(nieuw, default_cat)
    for product in nieuw:
        product.foto_klein = thumbnail_url(product.image) or ""  # type: ignore[attr-defined]
    return nieuw
