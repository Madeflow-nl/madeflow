"""Een afgeronde bak van de ovenwekker vastleggen en optellen (ADR-0017).

De regels staan hier en niet alleen in de serializer: dit is het vangnet voor
elke aanroeper. Een bak telt een keer, hoort bij een product van de eigen
bakkerij, heeft een redelijk aantal en is van nu of van de afgelopen twee dagen.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from production.models import GemeldeBak
from products.models import Product

if TYPE_CHECKING:
    from core.models import Tenant

# Ruim boven wat een bak kan bevatten; houdt een losgeslagen apparaat binnen de perken.
MAX_AANTAL = 2000
MAX_OUDERDOM = timedelta(days=2)
# Klokverschil dat we een apparaat gunnen voor een tijdstip "in de toekomst".
KLOKSPELING = timedelta(minutes=5)
_BAK_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
# Een bak die 's avonds vanaf dit uur wordt afgerond, hoort bij de bakdag van
# morgen. Zelfde grens als de ovenwekker hanteert voor "vannacht".
AVONDGRENS_UUR = 18


def bakdatum_van(afgerond_op: datetime) -> date:
    """De bakdag waar een afgeronde bak bij hoort, in lokale tijd.

    Bakkers beginnen soms de avond ervoor: wat vanaf 18:00 uit de oven komt, is
    het brood van morgen.
    """
    lokaal = timezone.localtime(afgerond_op)
    dag = lokaal.date()
    return dag + timedelta(days=1) if lokaal.hour >= AVONDGRENS_UUR else dag


def meld_bak(
    tenant: Tenant,
    *,
    product_id: int,
    aantal: int,
    afgerond_op: datetime,
    bak_id: str,
    device_id: int | None = None,
    nu: datetime | None = None,
) -> tuple[GemeldeBak, bool]:
    """Leg een afgeronde bak vast; geeft ``(bak, nieuw)``.

    Bestaat ``bak_id`` al voor deze bakkerij, dan komt de bestaande bak terug
    met ``nieuw=False`` en verandert er niets, ook niet als de overige velden
    afwijken. Elke andere afwijking van de regels is een ``ValidationError``.
    """
    # audit: geen gebruikersactie - melding van de ovenwekker (apparaat, ADR-0017)
    if not isinstance(bak_id, str) or _BAK_ID.fullmatch(bak_id) is None:
        raise ValidationError("Ongeldig bak-id.")
    bestaand = GemeldeBak.objects.filter(tenant=tenant, bak_id=bak_id).first()
    if bestaand is not None:
        return bestaand, False

    if isinstance(aantal, bool) or not isinstance(aantal, int) or not 1 <= aantal <= MAX_AANTAL:
        raise ValidationError("Ongeldig aantal.")
    moment = nu or timezone.now()
    if timezone.is_naive(afgerond_op):
        raise ValidationError("Het tijdstip moet een tijdzone hebben.")
    if afgerond_op > moment + KLOKSPELING or afgerond_op < moment - MAX_OUDERDOM:
        raise ValidationError("Het tijdstip ligt buiten het venster.")
    product = Product.objects.filter(tenant=tenant, pk=product_id).first()
    if product is None:
        raise ValidationError("Onbekend product.")

    try:
        with transaction.atomic():
            bak = GemeldeBak.objects.create(
                tenant=tenant,
                product=product,
                bakdatum=bakdatum_van(afgerond_op),
                aantal=aantal,
                bak_id=bak_id,
                afgerond_op=afgerond_op,
                device_id=device_id,
            )
    except IntegrityError:
        # Twee meldingen van dezelfde bak tegelijk: de eerste won.
        return GemeldeBak.objects.get(tenant=tenant, bak_id=bak_id), False
    return bak, True


def gebakken_per_product(tenant: Tenant, dag: date) -> dict[int, int]:
    """Som van de gemelde bakken per product op *dag*; producten zonder melding ontbreken."""
    rijen = (
        GemeldeBak.objects.filter(tenant=tenant, bakdatum=dag)
        .values("product_id")
        .annotate(som=Sum("aantal"))
    )
    return {rij["product_id"]: rij["som"] for rij in rijen}
