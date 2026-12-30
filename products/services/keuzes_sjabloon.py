"""Een keuzelijst als sjabloon naar een andere zaak kopiëren (ADR-0025 Regel 7).

Alleen platformbeheer (management-command ``kopieer_keuzelijst``), nooit een bakker. De kopie
krijgt de lijst, de keuzes en hun meerprijzen; geen koppelingen aan producten en geen
bestellingen. Meerprijzen per prijscategorie gaan mee als de doelzaak een categorie met dezelfde
naam heeft; anders geldt het vaste bedrag van de keuze.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import transaction

from products.models import Keuzelijst, PriceCategory, ProductOption, ProductOptionPrice

if TYPE_CHECKING:
    from core.models import Tenant


@transaction.atomic
def kopieer_keuzelijst(bron: Keuzelijst, doel: Tenant) -> Keuzelijst:
    """Kopie van ``bron`` bij ``doel``; bestaat de naam al, dan krijgt hij "(kopie)" erachter."""
    # audit: geen gebruikersactie - platform-command, de command logt naar stdout
    if bron.tenant_id == doel.pk:
        raise ValueError("Bron en doel zijn dezelfde zaak.")
    naam = bron.naam
    if Keuzelijst.objects.for_tenant(doel).filter(naam=naam).exists():
        naam = f"{naam} (kopie)"
    kopie = Keuzelijst.objects.create(tenant=doel, naam=naam, volgorde=bron.volgorde)
    categorie_van = {c.name: c for c in PriceCategory.objects.for_tenant(doel)}
    for keuze in bron.keuzes.prefetch_related("category_prices__category").order_by(
        "display_order", "pk"
    ):
        nieuw = ProductOption.objects.create(
            lijst=kopie,
            name=keuze.name,
            price_adjustment=keuze.price_adjustment,
            getal=keuze.getal,
            is_active=keuze.is_active,
            display_order=keuze.display_order,
        )
        for rij in keuze.category_prices.all():
            categorie = categorie_van.get(rij.category.name)
            if categorie is not None:
                ProductOptionPrice.objects.create(
                    option=nieuw,
                    category=categorie,
                    price_adjustment=rij.price_adjustment,
                    is_available=rij.is_available,
                )
    return kopie
