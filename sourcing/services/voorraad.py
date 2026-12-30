"""Voorraadtelling-service: het ijkpunt van de massabalans vastleggen (sourcing C8b).

De bakker telt z'n fysieke voorraad in kg/g; deze service brengt dat naar grammen
(canonieke basis, dezelfde ``to_grams`` als de massabalans-inkoopkant) en legt het als
``Voorraadtelling`` vast. Fail-closed vangnet (ADR-0002 regel 2): een niet-massa-eenheid
kan geen ijkpunt zijn en wordt geweigerd, ook als een caller de buitendeur (serializer)
overslaat.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone
from django.utils.translation import gettext as _

from core.models import Tenant
from recipes.models import Ingredient
from recipes.services.recipe_import.units import to_grams
from sourcing.models import Voorraadtelling


def record_voorraadtelling(
    *,
    tenant: Tenant,
    ingredient: Ingredient,
    hoeveelheid: Decimal,
    eenheid: str = "kg",
    reden: str = "",
    teldatum: date | None = None,
) -> Voorraadtelling:
    """Leg een getelde voorraad vast (in grammen). Teldatum = vandaag als die ontbreekt.

    Fail-closed: een eenheid die niet naar grammen te brengen is (stuks/onbekend) levert
    geen ijkpunt op en geeft een ``ValueError`` i.p.v. een verzonnen getal.
    """
    # audit: geen gebruikersactie - geroepen vanuit de voorraad-telling-view (C8b), die zelf logt.
    teldatum = teldatum or timezone.localdate()
    if teldatum > timezone.localdate():
        raise ValueError(_("Voorraadtelling kan niet in de toekomst liggen."))
    grams = to_grams(hoeveelheid, eenheid).grams
    if grams is None:
        raise ValueError(_("Voorraadtelling vereist een gewichtseenheid (kg of g)."))
    return Voorraadtelling.objects.create(
        tenant=tenant,
        ingredient=ingredient,
        teldatum=teldatum,
        getelde_hoeveelheid=grams,
        reden=reden or "",
    )
