"""Teksten van het welkomstscherm en de maandbericht-keuze, per bakkerij.

De bakkerij vult ze in bij Instellingen, tab Teksten, kaart "De bakker"
(`BrandKit.welkom_intro`, `welkom_bestel_uitleg`, `maandbericht_tekst`). Een leeg
veld valt terug op een neutrale standaardzin, zodat een bakkerij zonder invulling
een nette pagina zonder gaten ziet. Zie docs/features/account-aanmaken.md.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from branding.models import BrandKit
    from core.models import Tenant

STANDAARD_INTRO = "Ik leg je kort uit wat je kunt met je nieuwe account."
STANDAARD_MAANDBERICHT = "Stuur me 1x per maand een bericht van de bakkerij."

# Telwoorden tot en met MAX_ORDER_CUTOFF_DAYS (core/constants.py, nu 7).
_DAGEN_IN_WOORDEN = {
    1: "een dag",
    2: "twee dagen",
    3: "drie dagen",
    4: "vier dagen",
    5: "vijf dagen",
    6: "zes dagen",
    7: "zeven dagen",
}


class WelkomTeksten(TypedDict):
    groet: str
    bestel_kop: str
    bestel_uitleg: str


def dagen_in_woorden(dagen: int) -> str:
    """Geeft het aantal dagen als woord ("twee dagen"); boven zeven als cijfer."""
    return _DAGEN_IN_WOORDEN.get(dagen, f"{dagen} dagen")


class StandaardTeksten(TypedDict):
    intro: str
    bestel_uitleg: str
    maandbericht: str


def _bestelgrens(tenant: Tenant) -> tuple[str, str]:
    """Kop en standaarduitleg van stap 1, uit `Tenant.order_cutoff_days`."""
    dagen = tenant.order_cutoff_days
    if dagen > 0:
        termijn = dagen_in_woorden(dagen)
        return (
            f"Bestel {termijn} van tevoren",
            f"Bestel uiterlijk {termijn} van tevoren, dan ligt je bestelling op tijd klaar.",
        )
    return (
        "Bestel op tijd",
        "Bestel voor de besteltijd, dan ligt je bestelling op tijd klaar.",
    )


def standaard_teksten(tenant: Tenant) -> StandaardTeksten:
    """De zinnen die gelden bij een leeg veld; het instelscherm toont ze als voorbeeld."""
    return {
        "intro": STANDAARD_INTRO,
        "bestel_uitleg": _bestelgrens(tenant)[1],
        "maandbericht": STANDAARD_MAANDBERICHT,
    }


def welkom_teksten(tenant: Tenant, brandkit: BrandKit) -> WelkomTeksten:
    """Stelt de groet en stap 1 van het welkomstscherm samen.

    Contract: zuiver lezen, geen query buiten de meegegeven objecten. De kop van
    stap 1 noemt de bestelgrens uit `Tenant.order_cutoff_days` in woorden; bij 0
    (bestellen op de dag zelf) noemt hij geen termijn.
    """
    naam = brandkit.bakker_naam.strip()
    intro = brandkit.welkom_intro.strip() or STANDAARD_INTRO
    groet = f"Mijn naam is {naam}. {intro}" if naam else intro

    bestel_kop, standaard_uitleg = _bestelgrens(tenant)
    return {
        "groet": groet,
        "bestel_kop": bestel_kop,
        "bestel_uitleg": brandkit.welkom_bestel_uitleg.strip() or standaard_uitleg,
    }


def maandbericht_tekst(brandkit: BrandKit) -> str:
    """De zin bij de maandbericht-keuze; leeg veld = de neutrale standaardzin."""
    return brandkit.maandbericht_tekst.strip() or STANDAARD_MAANDBERICHT
