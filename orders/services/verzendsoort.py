"""Rekenregel verzendsoort: ophalen, brievenbuspakje of pakket, en gratis of niet.

Zie docs/features/verzenden-per-post.md, sectie "Rekenregel". Pure functie: geen
database, geen prijzen. De server is de waarheid; het quote-endpoint en
``create_order`` gebruiken dezelfde functie en de browser toont alleen.

Alleen voor het post-pad. Bezorgen met dag (horeca, verzendproduct ``bezorgen``)
valt erbuiten: de aanroeper kiest wanneer deze functie geldt.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Any

from django.utils.translation import gettext, gettext_noop

# De reden staat in mand en checkout; vertaald bij het bepalen, in de taal van de klant (75T008).
PAST_DOOR_BRIEVENBUS = gettext_noop("Past door de brievenbus")
TE_VEEL_VOOR_BRIEVENBUS = gettext_noop("Te veel voor de brievenbus")
TE_ZWAAR_VOOR_BRIEVENBUS = gettext_noop("Te zwaar voor de brievenbus")
MET_PRODUCT_PAKKET = gettext_noop("Met %(naam)s wordt het een pakket")

_FULFILMENT_TYPES = ("pickup", "delivery")


@dataclass(frozen=True)
class VerzendRegel:
    """Eén mandregel met al opgeloste waarden (variant of ouder, zie de aanroeper)."""

    naam: str
    aantal: int
    per_pakje: int | None
    gewicht_gram: int | None


@dataclass(frozen=True)
class VerzendInstellingen:
    brievenbuspakje_aan: bool
    max_gram: int
    # Maximaal gewicht per pakket; leeg = één pakket per bestelling (oud gedrag).
    pakket_max_gram: int | None = None

    @classmethod
    def van_tenant(cls, tenant: Any) -> VerzendInstellingen:
        """Lees alleen het meegegeven tenant-object; geen query."""
        pakket_max = tenant.pakket_max_gram
        return cls(
            brievenbuspakje_aan=bool(tenant.brievenbuspakje_aan),
            max_gram=int(tenant.brievenbus_max_gram),
            pakket_max_gram=int(pakket_max) if pakket_max else None,
        )


@dataclass(frozen=True)
class Verzending:
    """Uitkomst: soort (None = ophalen), gratis, en de reden als hele zin."""

    soort: str | None
    gratis: bool
    reden: str
    past_door_brievenbus: bool
    # Aantal pakketten (alleen bij soort pakket meer dan 1); de verzendregel krijgt dit aantal.
    pakketten: int = 1


def totaal_gram(regels: Sequence[VerzendRegel]) -> int:
    """Gewicht van de mand in hele grammen; een regel zonder gewicht telt als 0 g."""
    return sum((regel.gewicht_gram or 0) * regel.aantal for regel in regels)


def aantal_pakketten(regels: Sequence[VerzendRegel], pakket_max_gram: int | None) -> int:
    """Gewicht gedeeld door het maximum per pakket, naar boven afgerond, minimaal 1.

    Leeg maximum (of 0): altijd 1, het gedrag van vóór verzendkosten per pakket.
    Gehele getallen, geen floats: 20000 g bij max 20000 is 1, 20001 g is 2.
    """
    if not pakket_max_gram or pakket_max_gram <= 0:
        return 1
    return max(1, -(-totaal_gram(regels) // pakket_max_gram))


def _brievenbus_reden(regels: Sequence[VerzendRegel], max_gram: int) -> str:
    """Leeg als alles in één brievenbuspakje past, anders waarom niet.

    Volgorde: het eerste product dat niet past, dan te veel (samen meer dan één
    pakje vol, exact gerekend met breuken), dan te zwaar.
    """
    vol = Fraction(0)
    for regel in regels:
        if not regel.per_pakje:  # leeg of 0 = past niet
            return gettext(MET_PRODUCT_PAKKET) % {"naam": regel.naam}
        vol += Fraction(regel.aantal, regel.per_pakje)
    if vol > 1:
        return gettext(TE_VEEL_VOOR_BRIEVENBUS)
    if totaal_gram(regels) > max_gram:
        return gettext(TE_ZWAAR_VOOR_BRIEVENBUS)
    return ""


def bepaal_verzending(
    regels: Sequence[VerzendRegel],
    instellingen: VerzendInstellingen,
    *,
    fulfilment_type: str,
    subtotaal_incl: Decimal,
    drempel_incl: Decimal | None,
) -> Verzending:
    """Bepaal de verzending van een mand (post-pad).

    - ophalen: geen verzending (soort ``None``, nooit kosten);
    - brievenbuspakje als de bakkerij dat aan heeft, alles past (som van
      aantal/N hooguit 1, N leeg of 0 = past niet) en het totaalgewicht hooguit
      ``max_gram`` is; een regel zonder gewicht telt als 0 g;
    - anders pakket, met de reden van het eerste wat niet past, en het aantal
      pakketten uit het gewicht (``aantal_pakketten``);
    - gratis als er een drempel is en het subtotaal incl hem haalt.

    Een lege mand geeft pakket zonder reden. Fail-closed: aantal 0 of negatief
    en een onbekend ``fulfilment_type`` geven een ``ValueError``.
    """
    if fulfilment_type not in _FULFILMENT_TYPES:
        raise ValueError(f"Onbekend fulfilment_type: {fulfilment_type!r}")
    if any(regel.aantal <= 0 for regel in regels):
        raise ValueError("Aantal moet positief zijn.")
    if fulfilment_type == "pickup":
        return Verzending(soort=None, gratis=True, reden="", past_door_brievenbus=False)
    gratis = drempel_incl is not None and subtotaal_incl >= drempel_incl
    pakketten = aantal_pakketten(regels, instellingen.pakket_max_gram)
    if not regels or not instellingen.brievenbuspakje_aan:
        return Verzending(
            soort="pakket",
            gratis=gratis,
            reden="",
            past_door_brievenbus=False,
            pakketten=pakketten,
        )
    reden = _brievenbus_reden(regels, instellingen.max_gram)
    if reden:
        return Verzending(
            soort="pakket",
            gratis=gratis,
            reden=reden,
            past_door_brievenbus=False,
            pakketten=pakketten,
        )
    return Verzending(
        soort="brievenbuspakje",
        gratis=gratis,
        reden=gettext(PAST_DOOR_BRIEVENBUS),
        past_door_brievenbus=True,
    )
