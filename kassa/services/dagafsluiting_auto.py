"""Automatische dagafsluiting: wat na sluitingstijd vrij over is, wordt derving.

Vers brood gaat niet mee naar de volgende dag (``docs/features/winkelpot.md``).
Een uur na sluitingstijd van de winkel boekt deze service per brood het vrije
restant als ``Leftover``, zodat het in het bestaande dervingbeeld landt zonder
dat de bakker iets invult.

Handwerk wint: staat er voor een product en die dag al een ``Leftover`` (de
bakker sloot zelf af, of een eerdere run), dan blijft die staan. Brood dat voor
een bestelling klaarligt is geen derving. Een artikel met een doorlopende
voorraad (boterkoek, een mes) blijft liggen en doet niet mee.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from django.utils import timezone

from core.models import Tenant
from core.services.activity_log import log_activity
from kassa.models import Leftover
from orders.services.winkel_open import winkel_status
from production.services.stock_estimate import houdt_voorraad_bij
from production.services.winkelstand import winkelstand
from products.models import Product

if TYPE_CHECKING:
    from datetime import date

logger = logging.getLogger(__name__)

# Zo lang na sluitingstijd wacht de afsluiting, zodat een late verkoop nog meetelt.
MARGE = timedelta(hours=1)


def _sluitmoment(tenant: Tenant, moment: datetime) -> datetime | None:
    """Het moment waarop de winkel vandaag dichtging, of ``None`` als ze vandaag niet open was."""
    status = winkel_status(tenant, moment)
    if status.locatie is None or status.sluit_om is None:
        return None
    lokaal = timezone.localtime(moment)
    return lokaal.replace(
        hour=status.sluit_om.hour, minute=status.sluit_om.minute, second=0, microsecond=0
    )


def sluit_dag_automatisch(tenant: Tenant, nu: datetime | None = None) -> int:
    """Boek het vrije restant van vandaag als derving; geeft het aantal geboekte producten.

    Doet niets als de schakelaar uit staat, er geen winkel is aangewezen, de
    winkel vandaag niet open was of het nog geen uur na sluitingstijd is. Een
    tweede run boekt niets opnieuw.
    """
    # audit: geen gebruikersactie - periodieke taak; elke boeking logt zelf met actor None
    moment = nu or timezone.now()
    if not tenant.bereiding_actief:
        return 0
    sluit = _sluitmoment(tenant, moment)
    if sluit is None or timezone.localtime(moment) < sluit + MARGE:
        return 0
    dag: date = timezone.localtime(moment).date()
    regels = [regel for regel in winkelstand(tenant, dag) if regel.vrij != 0]
    if not regels:
        return 0
    al_geboekt = set(
        Leftover.objects.filter(tenant=tenant, date=dag).values_list("product_id", flat=True)
    )
    producten = {
        product.pk: product
        for product in Product.objects.filter(
            tenant=tenant, pk__in=[regel.product_id for regel in regels]
        ).select_related("recipe")
    }
    geboekt = 0
    for regel in regels:
        product = producten.get(regel.product_id)
        if product is None or regel.product_id in al_geboekt or houdt_voorraad_bij(product):
            continue
        if regel.vrij < 0:
            logger.warning(
                "Automatische dagafsluiting: negatieve stand overgeslagen.",
                extra={"tenant_id": tenant.pk, "product_id": product.pk, "vrij": regel.vrij},
            )
            continue
        rij, nieuw = Leftover.objects.get_or_create(
            tenant=tenant, date=dag, product=product, defaults={"aantal_over": regel.vrij}
        )
        if not nieuw:
            continue
        log_activity(
            tenant=tenant,
            actor=None,
            action="derving_automatisch",
            target_type="leftover",
            target_id=rij.pk,
            target_label=f"{regel.naam} {dag}",
            changes={"aantal_over": regel.vrij},
        )
        geboekt += 1
    return geboekt


def sluit_alle_dagen_automatisch(nu: datetime | None = None) -> int:
    """Loop elke bakkerij met de winkelpot aan na; geeft het totaal aantal boekingen."""
    # audit: geen gebruikersactie - periodieke taak, schrijft alleen via sluit_dag_automatisch
    return sum(
        sluit_dag_automatisch(tenant, nu) for tenant in Tenant.objects.filter(bereiding_actief=True)
    )
