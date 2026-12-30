"""De gegevens voor het scherm "Winkelvoorraad nu".

Bundelt wat de bakker in een blik wil zien: de stand per brood van vandaag
(``winkelstand``), of de winkel open is (``winkel_status``), en per bereiding
waarvan het deeg vastligt de verdeling over haar verkoopdagen.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from django.utils import timezone

from core.constants import PRODUCTION_OVERVIEW_STATUSES
from orders.services.winkel_open import winkel_status
from production.models import BereidStand, Weekdag, WinkelBodem
from production.services.bereide_stand import vastgelegde_bereiding
from production.services.winkelstand import winkelstand
from products.models import Product
from products.services.stock_layer import weergavenaam

if TYPE_CHECKING:
    from datetime import date, datetime, time

    from core.models import Tenant
    from production.services.bereiding import Bereiding

# Zo ver vooruit zoekt het scherm naar bereidingen waarvan het deeg al vastligt.
VOORUIT_DAGEN = 6


def _uur(waarde: time | None) -> str | None:
    return waarde.strftime("%H:%M") if waarde else None


def _bereidingen(tenant: Tenant, dag: date, nu: datetime) -> list[Bereiding]:
    """De bereidingen die vastliggen en nog een verkoopdag vanaf *dag* hebben."""
    gevonden: dict[date, Bereiding] = {}
    for vooruit in range(VOORUIT_DAGEN + 1):
        bereiding = vastgelegde_bereiding(tenant, dag + timedelta(days=vooruit), nu)
        if bereiding is not None:
            gevonden.setdefault(bereiding.bereidingsdatum, bereiding)
    return [gevonden[datum] for datum in sorted(gevonden)]


def _bereiding_payload(tenant: Tenant, bereiding: Bereiding, nu: datetime) -> dict[str, Any] | None:
    """De verdeling over de verkoopdagen, of ``None`` als er voor geen brood een stand is."""
    from products.services.prepared_layer import bereide_ruimte

    pks = sorted(
        set(
            BereidStand.objects.filter(
                tenant=tenant, verkoopdatum__in=bereiding.verkoopdatums
            ).values_list("product_id", flat=True)
        )
    )
    if not pks:
        return None
    namen = {
        product.pk: weergavenaam(product)
        for product in Product.objects.filter(tenant=tenant, pk__in=pks).select_related("parent")
    }
    bodems = dict(
        WinkelBodem.objects.filter(tenant=tenant, product_id__in=pks).values_list(
            "product_id", "minimum"
        )
    )
    dagen: list[dict[str, Any]] = []
    for verkoopdatum in bereiding.verkoopdatums:
        ruimte = bereide_ruimte(
            pks, verkoopdatum, tenant, nu, statuses=PRODUCTION_OVERVIEW_STATUSES
        )
        broden: list[dict[str, Any]] = [
            {
                "product_id": pk,
                "naam": namen.get(pk, ""),
                "totaal": per_dag[verkoopdatum].totaal,
                "besteld": per_dag[verkoopdatum].besteld,
                "extra": per_dag[verkoopdatum].totaal - per_dag[verkoopdatum].besteld,
                "bodem": bodems.get(pk),
            }
            for pk, per_dag in ruimte.items()
        ]
        dagen.append(
            {
                "datum": verkoopdatum.isoformat(),
                "weekdag": Weekdag(verkoopdatum.weekday()).label,
                "broden": sorted(broden, key=lambda brood: str(brood["naam"]).lower()),
            }
        )
    return {"bereidingsdatum": bereiding.bereidingsdatum.isoformat(), "dagen": dagen}


def winkelscherm(
    tenant: Tenant, dag: date | None = None, nu: datetime | None = None
) -> dict[str, Any]:
    """Alles wat het scherm toont, als kale dict voor de serializer."""
    # audit: geen gebruikersactie - readonly berekening voor het scherm
    moment = nu or timezone.now()
    vandaag = dag or timezone.localtime(moment).date()
    status = winkel_status(tenant, moment)
    regels = winkelstand(tenant, vandaag)
    return {
        "dag": vandaag.isoformat(),
        "bijgewerkt": timezone.localtime(moment).isoformat(timespec="seconds"),
        "winkel": {
            "aangewezen": status.locatie is not None,
            "naam": status.locatie.name if status.locatie else None,
            "open": status.open,
            "opent_om": _uur(status.opent_om),
            "sluit_om": _uur(status.sluit_om),
        },
        "wekker_gemeld": any(regel.gemeld for regel in regels),
        "broden": [
            {
                "product_id": regel.product_id,
                "naam": regel.naam,
                "gepland": regel.gepland,
                "gebakken": regel.gebakken,
                "gemeld": regel.gemeld,
                "verkocht": regel.verkocht,
                "gereserveerd": regel.gereserveerd,
                "gecorrigeerd": regel.gecorrigeerd,
                "afgeboekt": regel.afgeboekt,
                "ligt_er": regel.ligt_er,
                "vrij": regel.vrij,
            }
            for regel in regels
        ],
        "bereidingen": [
            payload
            for bereiding in _bereidingen(tenant, vandaag, moment)
            if (payload := _bereiding_payload(tenant, bereiding, moment)) is not None
        ],
    }
