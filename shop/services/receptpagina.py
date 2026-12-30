"""Receptweergave voor de winkelpagina van een recept (docs/features/winkelpaginas.md, "Recepten").

Zet ``Product.recept_inhoud`` om in wat de pagina en de ``Recipe``-markup tonen: per sectie een
tijdlijn (stappen met tijd), losse alinea's, een verloop (kneden, rusten), keuzes en genummerde
stappen, plus de producten uit de receptkoppeling met hun laagste prijs. Een ingrediënt dat bij
een van die producten hoort, linkt naar zijn pagina. Geen tekst verzonnen: alles komt uit de
inhoud.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db.models import Prefetch

from products.models import Kenmerk, PriceCategory, Product, ProductPrice
from shop.services.productpagina import zak_van
from shop.services.winkeloverzicht import zichtbare_producten
from sourcing.services.bio_claim import bio_producten

if TYPE_CHECKING:
    from core.models import Tenant


@dataclass
class Ingredient:
    hoeveelheid: str
    voor: str
    link: str
    na: str
    product: Product | None

    @property
    def tekst(self) -> str:
        return f"{self.hoeveelheid} {self.voor}{self.link}{self.na}".strip()


@dataclass
class Deel:
    kop: str
    titel: str
    intro: str
    tijdlijn: list[dict[str, Any]] = field(default_factory=list)
    alineas: list[dict[str, Any]] = field(default_factory=list)
    genummerd: list[dict[str, Any]] = field(default_factory=list)
    verloop: list[dict[str, Any]] = field(default_factory=list)
    keuzes: list[dict[str, Any]] = field(default_factory=list)
    tips: list[dict[str, str]] = field(default_factory=list)

    anker: str = ""

    @property
    def stappen(self) -> list[dict[str, Any]]:
        """Alle stappen in de volgorde van de pagina, elk met ``anker`` en ``naam``."""
        return self.tijdlijn + self.alineas + self.genummerd + self.verloop + self.keuzes


@dataclass
class Receptproduct:
    product: Product
    vanaf: Decimal | None
    meerdere: bool
    # Mag biologisch heten (``bio_claim``, zelfde regel als de productpagina); fail-closed uit.
    bio: bool = False
    # Bloem of meel: een product met het kenmerk Type, zoals op de bloemtypen-pagina.
    meel: bool = False


@dataclass
class Receptweergave:
    titel: str
    ondertitel: str
    kenmerken: list[dict[str, str]]
    delen: list[Deel]
    producten: list[Receptproduct]
    duur: str = ""
    categorie: str = ""
    tijden: dict[str, str] = field(default_factory=dict)
    gereedschap: list[str] = field(default_factory=list)
    trefwoorden: list[str] = field(default_factory=list)

    @property
    def tijden_tekst(self) -> list[str]:
        """ "Bakken 40 minuten", "Totaal ongeveer 32 uur": dezelfde tijden als in de markup."""
        uit = []
        if self.tijden.get("bakken"):
            uit.append(f"Bakken {duur_tekst(self.tijden['bakken'])}")
        if self.tijden.get("totaal"):
            uit.append(f"Totaal ongeveer {duur_tekst(self.tijden['totaal'])}")
        return uit

    @property
    def ingredienten(self) -> list[str]:
        """Alle ingrediënten in volgorde, voor ``recipeIngredient``."""
        return [i.tekst for d in self.delen for s in d.tijdlijn for i in s["ingredienten"]]

    @property
    def met_meel(self) -> bool:
        """Zit er bloem of meel uit de eigen winkel in? Dan linkt de pagina naar de verhalen."""
        return any(p.meel for p in self.producten)

    @property
    def opbrengst(self) -> str:
        eerste = self.kenmerken[0] if self.kenmerken else None
        return f"{eerste['waarde']} {eerste['label']}" if eerste else ""


def duur_tekst(duur: str) -> str:
    """ "PT40M" wordt "40 minuten", "PT1H30M" "1 uur en 30 minuten", "P7D" "7 dagen"."""
    delen = []
    for getal, eenheid in re.findall(r"(\d+)([DHM])", duur):
        n = int(getal)
        woord = {"D": ("dag", "dagen"), "H": ("uur", "uur"), "M": ("minuut", "minuten")}[eenheid]
        delen.append(f"{n} {woord[0] if n == 1 else woord[1]}")
    return " en ".join(delen)


_WOORD = re.compile(r"[a-zà-ÿ']{4,}")
# Wat na deze tekens komt, is een toelichting ("rozijnen, na het wellen", "roomboter (goed zacht)",
# "gewelde rozijnen aan het eind"), niet het ingrediënt zelf.
_TOELICHTING = re.compile(r",|\(| aan het | na het | tot | met | van ")


def _past(regel: str, woord: str, hoofd: str) -> bool:
    if regel == "gelijk":
        return woord == hoofd
    if regel == "eindigt":
        return woord.endswith(hoofd)
    return len(hoofd) >= 6 and woord.startswith(hoofd)


def koppel_ingredient(naam: str, producten: list[Product]) -> tuple[str, str, str, Product | None]:
    """Splits de naam in (voor, link, na) rond het woord dat bij een product hoort.

    Het kernwoord is het laatste woord van vier letters of meer vóór een toelichting: bij
    "gedroogde vijgen" is dat "vijgen", niet "gedroogde". Een product past als een woord in zijn
    naam gelijk is aan het kernwoord ("rozijnen" bij Sultana rozijnen), erop eindigt ("zout" bij
    Frans zeezout) of ermee begint bij een kernwoord van zes letters of meer ("abrikozen" bij
    Abrikozenstukjes; "spelt" past dus niet op Speltbloem). Passen er meer, dan wint het product
    met de meeste woorden uit de naam ("zwart sesamzaad" bij Zwart sesamzaad), dan het product
    waarvan de naam met het kernwoord begint ("roggemeel" bij Roggemeel, niet bij Roggedesem met
    roggemeel), dan de kortste naam. Geen product: alles in ``voor``.
    """
    kern_eind = m.start() if (m := _TOELICHTING.search(naam.lower())) else len(naam)
    woorden = list(_WOORD.finditer(naam.lower()[:kern_eind]))
    if not woorden:
        return naam, "", "", None
    kern = woorden[-1]
    hoofd = kern.group()
    alle = {w.group() for w in woorden}
    for regel in ("gelijk", "eindigt", "begint"):
        kandidaten = []
        for product in producten:
            productwoorden = _WOORD.findall(product.name.lower())
            if any(_past(regel, w, hoofd) for w in productwoorden):
                score = (
                    len(alle & set(productwoorden)),
                    productwoorden[0].startswith(hoofd),
                    -len(productwoorden),
                )
                kandidaten.append((score, product))
        if kandidaten:
            best = max(kandidaten, key=lambda k: k[0])[1]
            a, b = kern.span()
            return naam[:a], naam[a:b], naam[b:], best
    return naam, "", "", None


def _deel(sectie: dict[str, Any], producten: list[Product], anker: str) -> Deel:
    deel = Deel(sectie["kop"], sectie["titel"], sectie["intro"], tips=sectie.get("tips", []))
    deel.anker = anker
    naam = deel.titel or deel.kop
    los: list[dict[str, Any]] = []
    for stap in sectie["stappen"]:
        if stap.get("keuze"):
            deel.keuzes.append({**stap, "naam": stap["titel"]})
        elif stap["tijd"]:
            ingredienten = [
                Ingredient(i["hoeveelheid"], *koppel_ingredient(i["naam"], producten))
                for i in stap["ingredienten"]
            ]
            deel.tijdlijn.append(
                {**stap, "ingredienten": ingredienten, "naam": f"{stap['tijd']} {stap['titel']}"}
            )
        elif stap["titel"]:
            deel.verloop.append({**stap, "naam": stap["titel"]})
        elif stap["tekst"]:
            los.append({"tekst": stap["tekst"], "naam": naam})
    # Een reeks losse stappen zonder tijdlijn is een werkwijze (bakken): genummerd.
    if len(los) > 1 and not deel.tijdlijn:
        deel.genummerd = [{**s, "naam": f"{naam}, stap {n}"} for n, s in enumerate(los, 1)]
    else:
        deel.alineas = los
    for n, stap in enumerate(deel.stappen, 1):
        stap["anker"] = f"{anker}-{n}"
    return deel


def _ankers(secties: list[dict[str, Any]]) -> list[str]:
    """Een uniek anker per sectie uit de titel of de kop ("de-oven")."""
    uit: list[str] = []
    for i, s in enumerate(secties, 1):
        basis = re.sub(r"[^a-z0-9]+", "-", (s["titel"] or s["kop"]).lower()).strip("-") or "deel"
        uit.append(basis if basis not in uit else f"{basis}-{i}")
    return uit


def recept_producten(tenant: Tenant, recept: Product) -> list[Receptproduct]:
    """Zichtbare producten uit de receptkoppeling met hun laagste winkelprijs, of ze biologisch
    mogen heten en of het bloem of meel is (kenmerk Type)."""
    prijzen = Prefetch("prices", queryset=ProductPrice.objects.select_related("category"))
    varianten = Prefetch(
        "variants",
        queryset=Product.objects.filter(tenant=tenant, is_active=True, is_archived=False)
        .order_by("display_order", "weight_grams", "id")
        .prefetch_related(prijzen),
    )
    types = Prefetch(
        "kenmerken", queryset=Kenmerk.objects.filter(sleutel__iexact="type"), to_attr="types"
    )
    standaard = PriceCategory.objects.filter(tenant=tenant, is_default=True).first()
    producten = list(
        zichtbare_producten(tenant)
        .filter(in_recepten=recept)
        .prefetch_related(prijzen, varianten, types)
        .order_by("name", "pk")
    )
    bio = {p.pk for p in bio_producten(tenant.pk, producten)}
    uit: list[Receptproduct] = []
    for product in producten:
        zakken = [zak_van(v, standaard) for v in product.variants.all()] or [
            zak_van(product, standaard)
        ]
        bedragen = [z.prijs for z in zakken if z.prijs is not None]
        uit.append(
            Receptproduct(
                product,
                min(bedragen) if bedragen else None,
                len(bedragen) > 1,
                bio=product.pk in bio,
                meel=bool(product.types),
            )
        )
    return uit


def bouw_receptweergave(recept: Product, producten: list[Receptproduct]) -> Receptweergave | None:
    """De weergave van een recept, of None zonder receptinhoud."""
    inhoud = recept.recept_inhoud or {}
    if not recept.is_digitaal or not inhoud.get("secties"):
        return None
    gekoppeld = [p.product for p in producten if p.product.slug]
    secties = inhoud["secties"]
    return Receptweergave(
        titel=re.sub(r",?\s*recept$", "", recept.name, flags=re.IGNORECASE) or recept.name,
        ondertitel=inhoud.get("ondertitel", ""),
        kenmerken=inhoud.get("kenmerken", []),
        delen=[_deel(s, gekoppeld, a) for s, a in zip(secties, _ankers(secties), strict=True)],
        producten=producten,
        duur=inhoud.get("duur", ""),
        categorie=inhoud.get("categorie", ""),
        tijden=inhoud.get("tijden", {}),
        gereedschap=inhoud.get("gereedschap", []),
        trefwoorden=inhoud.get("trefwoorden", []),
    )
