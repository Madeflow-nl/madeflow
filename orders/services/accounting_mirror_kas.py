"""Boekhoudspiegel voor de kas: sluiten de echte tellingen, en sluit de kas in het pakket?

PLAN_KASLADES COMMIT_7 (PLAN_BOEKHOUD_SPIEGEL COMMIT_5). Alleen lezen. Per telling:
- de telling zelf: verwacht = start + systeem, verschil = geteld - verwacht, rest = geteld - afdracht;
- de ketting: het startbedrag is het restbedrag van de vorige telling van dezelfde la;
- de kas in het pakket: wat de dagomzet over de periode als contant boekte, tegen wat de telling
  aan contant zag (``systeem_kasgeld``). De dagomzet telt per besteldag en de telling per
  betaalmoment; aan de randen kan geld een periode schuiven, over de hele ketting moet het sluiten.
Na de boeking van de afdracht staat in het pakket dan per la precies het restbedrag.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

KLOPT = "klopt"
VERSCHIL = "verschil"
_ZERO = Decimal("0")


@dataclass
class KasToets:
    telling: int
    status: str
    dagomzet_contant: Decimal
    systeem_kasgeld: Decimal
    lines: list[str] = field(default_factory=list)


def _contant_in_dagomzet(tenant: Any, telling: Any) -> Decimal:
    from orders.models import DailyRevenue

    la = telling.kaslade
    eigen = "" if la is None or la.standaard else str(la.pk)
    totaal = _ZERO
    for row in DailyRevenue.objects.filter(
        tenant=tenant, date__range=(telling.periode_start, telling.periode_eind)
    ):
        for item in row.payment_breakdown or []:
            if str(item.get("method")) == "contant" and str(item.get("kaslade") or "") == eigen:
                totaal += Decimal(str(item.get("amount") or "0"))
    return totaal


def toets_telling(tenant: Any, telling: Any, vorige: Any | None) -> KasToets:
    lines = []
    if telling.verwacht_in_la != telling.startbedrag + telling.systeem_kasgeld:
        lines.append("verwacht is niet start plus systeem")
    if telling.verschil != telling.totaal_geteld - telling.verwacht_in_la:
        lines.append("verschil is niet geteld min verwacht")
    if telling.restbedrag != telling.totaal_geteld - telling.bankafdracht:
        lines.append("rest is niet geteld min afdracht")
    if vorige is not None and telling.startbedrag != vorige.restbedrag:
        lines.append(
            f"start {telling.startbedrag} is niet de rest van de vorige ({vorige.restbedrag})"
        )
    dagomzet = _contant_in_dagomzet(tenant, telling)
    if dagomzet != telling.systeem_kasgeld:
        lines.append(f"dagomzet contant {dagomzet}, telling zag {telling.systeem_kasgeld}")
    return KasToets(
        telling=telling.pk,
        status=VERSCHIL if lines else KLOPT,
        dagomzet_contant=dagomzet,
        systeem_kasgeld=telling.systeem_kasgeld,
        lines=lines,
    )


def toets_ketting(tenant: Any) -> tuple[list[KasToets], Decimal]:
    """Alle tellingen per la in volgorde, en het verschil dagomzet min telling over de hele ketting."""
    from kassa.models import Kastelling

    uitslag: list[KasToets] = []
    vorige_per_la: dict[Any, Any] = {}
    for telling in (
        Kastelling.objects.filter(tenant=tenant)
        .select_related("kaslade")
        .order_by("geteld_op", "pk")
    ):
        sleutel = telling.kaslade_id
        uitslag.append(toets_telling(tenant, telling, vorige_per_la.get(sleutel)))
        vorige_per_la[sleutel] = telling
    rest = sum((t.dagomzet_contant - t.systeem_kasgeld for t in uitslag), _ZERO)
    return uitslag, rest
