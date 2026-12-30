"""Titel en beschrijving voor het zoekresultaat (docs/features/winkelpaginas.md, "Zoektekst").

Wat een zoekmachine onder de blauwe link zet, komt uit ``<title>`` en de metabeschrijving. De
pagina's zelf zijn rijk (type, maten, prijs, herkomst), dus de zoektekst wordt uit dezelfde
gegevens opgebouwd in plaats van uit één korte zin. Alleen pure functies: de view levert de
gegevens aan, hier wordt niets opgehaald en niets verzonnen.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from shop.services.productpagina import Productpagina, Zak
    from shop.services.receptpagina import Receptweergave

SCHEIDING = " | "
TITEL_MAX = 65  # langer kapt Google af; dan valt de winkelnaam weg, niet de inhoud
BESCHRIJVING_MAX = 155
_ZIN_MIN = 70  # een afgekapte beschrijving eindigt alleen op een zin als er genoeg overblijft
_RECEPT_STAART = ", recept"
_MAAT = re.compile(r"^±?\s?\d+([.,]\d+)?\s?(g|kg|ml|cl|l|liter)$", re.IGNORECASE)


def paginatitel(kern: str, winkelnaam: str) -> str:
    """ "Kern | Winkel"; past dat niet binnen de grens, dan alleen de kern."""
    kern = kern.strip()
    if not kern:
        return winkelnaam
    volledig = f"{kern}{SCHEIDING}{winkelnaam}"
    return volledig if len(volledig) <= TITEL_MAX else kern


def knip(tekst: str, grens: int = BESCHRIJVING_MAX) -> str:
    """Kort in op een hele zin als dat kan, anders op een heel woord met een beletselteken."""
    tekst = " ".join(tekst.split())
    if len(tekst) <= grens:
        return tekst
    stuk = tekst[:grens]
    zin = max(stuk.rfind(". "), stuk.rfind("? "), stuk.rfind("! "))
    if zin >= _ZIN_MIN:
        return stuk[: zin + 1]
    woord = stuk[: grens - 1].rsplit(" ", 1)[0].rstrip(" ,;:.")
    return f"{woord}…"


def bedrag(prijs: Decimal) -> str:
    """ "€ 3,75" zoals op de pagina."""
    return f"€ {prijs:.2f}".replace(".", ",")


def opsomming(delen: list[str]) -> str:
    """ "a, b en c"."""
    if len(delen) < 2:
        return "".join(delen)
    return f"{', '.join(delen[:-1])} en {delen[-1]}"


def _maten(zakken: list[Zak]) -> list[str]:
    """De zaklabels als ze allemaal een maat zijn ("1 kg", "500 g"), anders niets."""
    labels = [z.label.strip() for z in zakken]
    if len(labels) < 2 or not all(_MAAT.match(label) for label in labels):
        return []
    return labels


def _laagste(zakken: list[Zak]) -> Decimal | None:
    prijzen = [z.prijs for z in zakken if z.prijs is not None]
    return min(prijzen) if prijzen else None


def product_titel(pagina: Productpagina) -> str:
    """Naam plus wat een zoeker intikt: biologisch, het type en de maten; anders "kopen"."""
    naam = pagina.product.name
    extra: list[str] = []
    bio = (pagina.bio or pagina.bio_eigen) and "bio" not in naam.lower()
    kenmerk = " ".join(d for d in ("biologisch" if bio else "", pagina.type_nu) if d)
    if kenmerk:
        extra.append(kenmerk)
    maten = _maten(pagina.zakken)
    if maten:
        extra.append(f"{maten[0]} tot {maten[-1]}")
    if not extra:
        return f"{naam} kopen"
    return ", ".join([naam, *extra])


def product_beschrijving(pagina: Productpagina, *, per_post: bool) -> str:
    """De lange tekst vooraan, met maten, vanaf-prijs, beoordeling en bezorging erachter."""
    product = pagina.product
    staart: list[str] = []
    maten = _maten(pagina.zakken)
    laagste = _laagste(pagina.zakken)
    if laagste is not None:
        if maten:
            staart.append(f"{opsomming(maten)} vanaf {bedrag(laagste)}.")
        elif len(pagina.zakken) > 1:
            staart.append(f"Vanaf {bedrag(laagste)}.")
        else:
            staart.append(f"{bedrag(laagste)}.")
    if pagina.beoordeling:
        gemiddelde = str(pagina.beoordeling["gemiddelde"]).replace(".", ",")
        staart.append(f"Beoordeeld met {gemiddelde} uit 5 ({pagina.beoordeling['aantal']} keer).")
    if per_post:
        staart.append("Afhalen of opgestuurd.")
    einde = " ".join(staart)
    tekst = product.description or product.short_description or ""
    ruimte = BESCHRIJVING_MAX - len(einde) - 1
    begin = knip(tekst, ruimte) if tekst and ruimte >= _ZIN_MIN else ""
    return " ".join(d for d in (begin, einde) if d) or product.effective_short_description


def _zonder_bio(tekst: str) -> bool:
    return "biolog" not in tekst.lower() and "bio " not in f"{tekst.lower()} "


def categorie_titel(naam: str, *, te_koop: bool, bio: bool = False) -> str:
    """ "Meel & bloem kopen"; een schap met alleen gratis recepten heet gewoon zoals het heet.

    ``bio``: elk product in het schap mag biologisch heten (view, ``bio_producten``). Achteraan,
    zoals bij de producttitel, want "biologisch(e)" vooraan hangt af van het lidwoord.
    """
    titel = f"{naam} kopen" if te_koop else naam
    return f"{titel}, biologisch" if bio and _zonder_bio(naam) else titel


def categorie_beschrijving(
    naam: str,
    winkelnaam: str,
    aantal: int,
    productnamen: list[str],
    eigen_zin: str = "",
    *,
    bio: bool = False,
) -> str:
    """De eigen zin van de bakker vooraan, dan de producten bij naam; nooit een sjabloonzin.

    ``bio`` zet "biologisch" in de standaardzin; de eigen zin van de bakker blijft van hem.
    """
    if not productnamen:
        return knip(eigen_zin or f"{naam} van {winkelnaam}.")
    soort = "producten"
    if all(n.lower().endswith(_RECEPT_STAART) for n in productnamen):
        # "Desembrood, recept" leest in een opsomming als twee dingen; de naam zelf blijft zo.
        productnamen = [n[: -len(_RECEPT_STAART)] for n in productnamen]
        soort = "recepten"
    if aantal <= len(productnamen):
        producten = f"{opsomming(productnamen)}."
    else:
        producten = f"{aantal} {soort}, waaronder {opsomming(productnamen)}."
    if eigen_zin:
        zin = eigen_zin.strip()
        zin = zin if zin[-1:] in ".!?" else f"{zin}."
        return knip(f"{zin} {producten[:1].upper()}{producten[1:]}")
    if bio and _zonder_bio(naam):
        return knip(f"{naam} van {winkelnaam}, biologisch: {producten}")
    return knip(f"{naam} van {winkelnaam}: {producten}")


def vraag_beschrijving(alinea: str, bio_namen: list[str]) -> str:
    """Het antwoord vooraan; met biologisch meel of bloem erbij een korte staart met de namen.

    De staart krijgt eerst zijn plek, het antwoord wordt op een hele zin of woord ingekort.
    """
    if not bio_namen:
        return knip(alinea)
    staart = f"Biologisch: {opsomming(bio_namen[:2])}."
    ruimte = BESCHRIJVING_MAX - len(staart) - 1
    if ruimte < _ZIN_MIN:
        return knip(alinea)
    return f"{knip(alinea, ruimte)} {staart}"


def recept_titel(weergave: Receptweergave) -> str:
    """ "Desembrood recept: vier broden met natuurlijke desem"."""
    ondertitel = weergave.ondertitel.strip().rstrip(".")
    if not ondertitel:
        return f"{weergave.titel} recept"
    return f"{weergave.titel} recept: {ondertitel[:1].lower()}{ondertitel[1:]}"


def recept_beschrijving(weergave: Receptweergave, winkelnaam: str) -> str:
    """Ondertitel, duur en de gekoppelde ingrediënten uit de winkel."""
    delen = [weergave.ondertitel.strip()]
    if weergave.duur:
        delen.append(f"Recept voor thuis, {weergave.duur}.")
    namen = [p.product.name for p in weergave.producten][:3]
    if namen:
        delen.append(f"Met {opsomming(namen)}.")
    delen.append(f"Gratis recept van {winkelnaam}, alles in grammen.")
    return knip(" ".join(d for d in delen if d))


def unieke_plekken(namen: list[str], hooguit: int = 4) -> list[str]:
    """Elke plek één keer: "Bakkerij X (extra kerstdag 23 december)" telt als "Bakkerij X"."""
    kaal = [re.sub(r"\s*\([^)]*\)\s*$", "", naam).strip() for naam in namen]
    return list(dict.fromkeys(n for n in kaal if n))[:hooguit]


def plaatsen_titel(basis: str, plaatsen: list[str]) -> str:
    """ "Waar je ons brood vindt: Appelscha, Sneek en Wolvega" (unieke plaatsen, hooguit vijf)."""
    uniek = list(dict.fromkeys(p for p in plaatsen if p))[:5]
    return f"{basis}: {opsomming(uniek)}" if uniek else basis
