"""De website-stekkerdoos: alle gegevens die een website over een maker wil tonen.

Eén request-vrije bron (PLAN_WEBSITE_STEKKERDOOS, docs/features/website-stekkerdoos.md). Een
websiteontwerp (een map met sjabloon, CSS en JS) leest alleen ``site_gegevens``; zo kan een
nieuw ontwerp of maatwerk zonder Python, en kan dezelfde bron later achter een API.

Contract: alleen platte waarden (tekst, getallen, datums, tuples van dataclasses), nooit
modelobjecten of QuerySets. Binnen een contractversie komen velden er alleen bij; weghalen of
de betekenis veranderen is een nieuwe versie. ``naar_dict`` geeft dezelfde gegevens als JSON-
klare dict. Prijzen zijn altijd de consumentenprijs (standaard-prijscategorie): persoonlijke
prijzen blijven in de bestelmodule. De feedbacktekst uit de reviewmail komt er nooit in.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from django.core.cache import cache

from core.models import Tenant

CONTRACT_VERSIE = 1
CACHE_SECONDEN = 60  # tijdgebonden delen (aftelklok, "nieuw") lopen hooguit een minuut achter
MAX_TEKST = 400
MAX_MOMENTEN = 6
MAX_ASSORTIMENT = 300

# Vrije teksten per ontwerp (BrandKit.ontwerp_teksten); alleen deze sleutels gaan door.
TEKST_SLEUTELS = (
    "woord",
    "intro",
    "lamp",
    "stelling",
    "kaart_titel",
    "citaat",
    "citaat_naam",
    "tijdlijn_titel",
    "tijdlijn_noot",
    "bestel_titel",
)
# Oude sleutels van Atelier (26 nov) blijven werken.
TEKST_ALIASSEN = {"nacht_titel": "tijdlijn_titel", "nacht_noot": "tijdlijn_noot"}


@dataclass(frozen=True)
class Sterren:
    gemiddelde: Decimal
    aantal: int


@dataclass(frozen=True)
class Maker:
    naam: str
    slogan: str
    over_kop: str
    over_tekst: str
    logo_url: str
    held_url: str
    aankondiging: str
    bestel_url: str


@dataclass(frozen=True)
class Aanbodregel:
    id: int
    naam: str
    sub: str
    noot: str
    noot_nl: bool
    categorie: str
    url: str
    foto_url: str
    prijs: Decimal | None
    nieuw: bool
    beschikbaar_vanaf: date | None
    sterren: Sterren | None = None


@dataclass(frozen=True)
class Assortimentregel:
    """Eén product uit het hele assortiment (``assortiment``), ook zonder foto."""

    id: int
    naam: str
    beschrijving: str
    categorie: str
    url: str
    prijs: Decimal | None
    dagen: tuple[int, ...]  # ISO-weekdagen waarop het te krijgen is; leeg = elke afhaaldag
    beschikbaar_vanaf: date | None
    beschikbaar_tot: date | None


@dataclass(frozen=True)
class VolgendMoment:
    """Eerstvolgende afhaal- of leverdag en wanneer de bestelling ervoor sluit."""

    datum: date
    sluit_om: datetime


@dataclass(frozen=True)
class Afhaalpunt:
    naam: str
    adres: str
    openingstijden: str
    foto_url: str


@dataclass(frozen=True)
class Recensie:
    naam: str
    sterren: int
    tekst: str


@dataclass(frozen=True)
class Recensies:
    score: str
    aantal: int
    items: tuple[Recensie, ...] = ()


@dataclass(frozen=True)
class Tijdmoment:
    tijd: str
    kop: str
    tekst: str
    data: tuple[str, ...] = ()
    foto_url: str = ""


@dataclass(frozen=True)
class SiteGegevens:
    versie: int
    ontwerp: str
    taal: str
    maker: Maker
    huisstijl: dict[str, str]
    teksten: dict[str, str]
    hoeken: tuple[str, ...]
    aanbod: tuple[Aanbodregel, ...]
    categorieen: tuple[str, ...]
    volgend_moment: VolgendMoment | None
    afhaalpunten: tuple[Afhaalpunt, ...]
    recensies: Recensies
    tijdlijn: tuple[Tijdmoment, ...] = field(default_factory=tuple)


def _tekst(bron: dict[str, Any], sleutel: str, terugval: str = "") -> str:
    waarde = bron.get(sleutel)
    if not isinstance(waarde, str):
        return terugval
    return waarde.strip()[:MAX_TEKST] or terugval


def _lijst(bron: dict[str, Any], sleutel: str) -> list[Any]:
    waarde = bron.get(sleutel)
    return waarde if isinstance(waarde, list) else []


def schone_teksten(ruw: Any) -> dict[str, str]:
    """Alleen bekende sleutels, alleen tekst, ingekort; al het andere valt weg."""
    bron = ruw if isinstance(ruw, dict) else {}
    uit: dict[str, str] = {}
    for oud, nieuw in TEKST_ALIASSEN.items():
        if nieuw not in bron and oud in bron:
            bron = {**bron, nieuw: bron[oud]}
    for sleutel in TEKST_SLEUTELS:
        waarde = _tekst(bron, sleutel)
        if waarde:
            uit[sleutel] = waarde
    return uit


def _tijdlijn(ruw: Any, fotos: dict[str, str]) -> tuple[Tijdmoment, ...]:
    uit = []
    for m in (ruw if isinstance(ruw, list) else [])[:MAX_MOMENTEN]:
        if not isinstance(m, dict) or not _tekst(m, "kop"):
            continue
        data = tuple(d[:40] for d in _lijst(m, "data") if isinstance(d, str))[:3]
        uit.append(
            Tijdmoment(
                tijd=_tekst(m, "tijd")[:12],
                kop=_tekst(m, "kop"),
                tekst=_tekst(m, "tekst"),
                data=data,
                foto_url=fotos.get(_tekst(m, "foto").lower(), ""),
            )
        )
    return tuple(uit)


def _url(bestand: Any) -> str:
    try:
        return str(bestand.url) if bestand else ""
    except ValueError:  # veld zonder bestand
        return ""


def _aanbod(tenant: Tenant, taal: str | None) -> tuple[Aanbodregel, ...]:
    from shop.services.atelier import kaartregels

    regels = []
    for r in kaartregels(tenant, taal):
        p = r.product
        sterren = Sterren(r.sterren.gemiddelde, r.sterren.aantal) if r.sterren else None
        regels.append(
            Aanbodregel(
                id=p.pk,
                naam=r.naam,
                sub=r.sub,
                noot=r.noot,
                noot_nl=r.noot_nl,
                categorie=r.categorie,
                url=r.url,
                foto_url=_url(p.image),
                prijs=getattr(p, "retail_price", None),
                nieuw=bool(getattr(p, "is_new", False)),
                beschikbaar_vanaf=p.available_from,
                sterren=sterren,
            )
        )
    return tuple(regels)


def bouw_assortiment(
    tenant: Tenant, taal: str | None = None, met_kassa: bool = False
) -> tuple[Assortimentregel, ...]:
    """Het hele assortiment dat een bezoeker mag zien, per categorie; zonder cache.

    Zelfde zichtbaarheidsregel en consumentenprijs als de homepage (``winkel_producten``),
    maar zonder de fotoselectie van de kaart: dit is de volledige lijst (``/llms.txt``).
    """
    from django.db.models import Prefetch, Q
    from django.utils import timezone
    from django.utils.text import Truncator

    from products.models.category import ProductCategory
    from shop.services.atelier import winkel_url
    from shop.services.homepage_service import winkel_producten, zet_weergaveprijzen

    basis, standaard = winkel_producten(tenant, met_kassa=met_kassa)
    if standaard is None:
        return ()
    # Een product waarvan de laatste dag voorbij is, is niet meer te bestellen.
    basis = basis.filter(
        Q(available_until__isnull=True) | Q(available_until__gte=timezone.localdate())
    )
    # Alleen categorieën die de webshop zelf toont (zelfde regel als de catalogus-API).
    zichtbaar = Prefetch(
        "categories",
        queryset=ProductCategory.objects.filter(
            tenant=tenant, is_active=True, show_in_webshop=True
        ),
    )
    producten = list(basis.prefetch_related(zichtbaar).order_by("name")[:MAX_ASSORTIMENT])
    zet_weergaveprijzen(producten, standaard)
    if taal:
        from products.services.translated_content import toon_vertaald

        toon_vertaald(tenant=tenant, language=taal, products=producten)
    winkel = winkel_url()

    def volgorde(p: Any) -> tuple[int, int, str, str]:
        cats = list(p.categories.all())
        if not cats:
            return (1, 0, "", p.name.lower())
        return (0, cats[0].display_order, cats[0].name.lower(), p.name.lower())

    regels = []
    for p in sorted(producten, key=volgorde):
        cats = list(p.categories.all())
        regels.append(
            Assortimentregel(
                id=p.pk,
                naam=p.name,
                beschrijving=Truncator(p.effective_short_description or "").words(25),
                categorie=cats[0].name if cats else "",
                url=f"{winkel}?product={p.pk}",
                prijs=getattr(p, "retail_price", None),
                dagen=tuple(sorted(int(d) for d in (p.available_days or []))),
                beschikbaar_vanaf=p.available_from,
                beschikbaar_tot=p.available_until,
            )
        )
    return tuple(regels)


def _afhaalpunten(tenant: Tenant, taal: str | None) -> tuple[Afhaalpunt, ...]:
    from django.utils import timezone

    from orders.models import PickupLocation

    locaties = list(
        PickupLocation.objects.for_tenant(tenant).bookable_on(timezone.localdate()).order_by("name")
    )
    if taal:
        from shop.services.translated_content import toon_vertaalde_instructies

        toon_vertaalde_instructies(tenant=tenant, language=taal, locations=locaties)
    return tuple(
        Afhaalpunt(
            naam=loc.name,
            adres=", ".join(d.strip() for d in (loc.address or "").splitlines() if d.strip()),
            openingstijden=loc.formatted_opening_hours or "",
            foto_url=loc.get_image_url(),
        )
        for loc in locaties
    )


def _recensies(tenant: Tenant) -> Recensies:
    if not tenant.google_place_id:
        return Recensies(score="", aantal=0)
    from shop.services.atelier import recensies_op_volgorde
    from shop.services.homepage_service import get_google_reviews_for_display

    weergave = get_google_reviews_for_display(
        tenant.google_place_id, tenant_id=tenant.pk, sortering="most_relevant"
    )
    items = tuple(
        Recensie(naam=r["name"], sterren=r["stars_display"].count("★"), tekst=r["text"])
        for r in recensies_op_volgorde(weergave["reviews"])
    )
    return Recensies(score=weergave["review_score"], aantal=weergave["review_count"], items=items)


def bouw_site_gegevens(tenant: Tenant, taal: str | None = None) -> SiteGegevens:
    """Zonder cache; ``site_gegevens`` is de ingang die de rest van de code gebruikt."""
    from branding.models import BrandKit
    from branding.services.brandkit import get_hero_image, get_logo
    from branding.services.theme import get_theme_tokens
    from shop.services.atelier import volgende_bakdag, winkel_url

    brandkit = BrandKit.load(tenant)
    ruw = brandkit.ontwerp_teksten if isinstance(brandkit.ontwerp_teksten, dict) else {}
    aanbod = _aanbod(tenant, taal)
    fotos = {r.naam.lower(): r.foto_url for r in aanbod}
    bakdag = volgende_bakdag(tenant)
    aankondiging = ""
    if (
        brandkit.announcement_active
        and brandkit.announcement_text
        and not brandkit.announcement_expired
    ):
        aankondiging = brandkit.announcement_text
    return SiteGegevens(
        versie=CONTRACT_VERSIE,
        ontwerp=brandkit.website_ontwerp,
        taal=taal or "nl",
        maker=Maker(
            naam=tenant.name,
            slogan=brandkit.tagline or "",
            over_kop=brandkit.about_heading or "",
            over_tekst=brandkit.about_text or "",
            logo_url=_url(get_logo(tenant)),
            held_url=_url(get_hero_image(tenant)),
            aankondiging=aankondiging,
            bestel_url=winkel_url(),
        ),
        huisstijl=dict(get_theme_tokens(tenant)),
        teksten=schone_teksten(ruw),
        hoeken=tuple(h[:60] for h in _lijst(ruw, "hoeken") if isinstance(h, str))[:2],
        aanbod=aanbod,
        categorieen=tuple(dict.fromkeys(r.categorie for r in aanbod if r.categorie)),
        volgend_moment=VolgendMoment(*bakdag) if bakdag else None,
        afhaalpunten=_afhaalpunten(tenant, taal),
        recensies=_recensies(tenant),
        tijdlijn=_tijdlijn(ruw.get("momenten"), fotos),
    )


def _generatie_sleutel(tenant_id: int) -> str:
    return f"site:generatie:{tenant_id}"


def generatie(tenant_id: int) -> int:
    return int(cache.get(_generatie_sleutel(tenant_id)) or 0)


def verhoog_generatie(tenant_id: int) -> None:
    """Na een wijziging aan inhoud: de volgende bezoeker krijgt meteen verse gegevens."""
    sleutel = _generatie_sleutel(tenant_id)
    try:
        cache.incr(sleutel)
    except ValueError:  # nog geen teller
        cache.set(sleutel, 1, None)


def cache_sleutel(tenant: Tenant, taal: str | None, ontwerp: str) -> str:
    return f"site:{tenant.pk}:{taal or 'nl'}:{ontwerp}:{generatie(tenant.pk)}:v{CONTRACT_VERSIE}"


def site_gegevens(tenant: Tenant, taal: str | None = None) -> SiteGegevens:
    """De stekkerdoos: gecachet per tenant, taal, ontwerp, generatie en contractversie."""
    from branding.models import BrandKit

    sleutel = cache_sleutel(tenant, taal, BrandKit.load(tenant).website_ontwerp)
    gecachet = cache.get(sleutel)
    if isinstance(gecachet, SiteGegevens):
        return gecachet
    gegevens = bouw_site_gegevens(tenant, taal)
    cache.set(sleutel, gegevens, CACHE_SECONDEN)
    return gegevens


def assortiment(
    tenant: Tenant, taal: str | None = None, met_kassa: bool = False
) -> tuple[Assortimentregel, ...]:
    """Het hele assortiment, gecachet zoals ``site_gegevens`` (zelfde generatieteller).

    ``met_kassa``: ook wat alleen aan de kassa te koop is, voor de menukaart (``/kaart/``).
    """
    kassa = ":kassa" if met_kassa else ""
    sleutel = (
        f"site:assortiment:{tenant.pk}:{taal or 'nl'}{kassa}:{generatie(tenant.pk)}"
        f":v{CONTRACT_VERSIE}"
    )
    gecachet = cache.get(sleutel)
    if isinstance(gecachet, tuple):
        return gecachet
    regels = bouw_assortiment(tenant, taal, met_kassa=met_kassa)
    cache.set(sleutel, regels, CACHE_SECONDEN)
    return regels


def _plat(waarde: Any) -> Any:
    if isinstance(waarde, dict):
        return {k: _plat(v) for k, v in waarde.items()}
    if isinstance(waarde, list | tuple):
        return [_plat(v) for v in waarde]
    if isinstance(waarde, date | datetime):
        return waarde.isoformat()
    if isinstance(waarde, Decimal):
        return str(waarde)
    return waarde


def naar_dict(gegevens: SiteGegevens) -> dict[str, Any]:
    """Dezelfde gegevens als JSON-klare dict (voor een latere API of export)."""
    plat: dict[str, Any] = _plat(asdict(gegevens))
    return plat


def _prijs(prijs: Decimal | None) -> str:
    return f"€ {prijs:.2f}".replace(".", ",") if prijs is not None else ""


def _dagen(dagen: tuple[int, ...]) -> str:
    from django.utils.dates import WEEKDAYS_ABBR

    return ", ".join(str(WEEKDAYS_ABBR[d - 1]) for d in dagen if 1 <= d <= 7)


def _datum(d: date) -> str:
    """ "5 december", met jaartal als het niet dit jaar is."""
    from django.utils import timezone
    from django.utils.formats import date_format

    return date_format(d, "j F" if d.year == timezone.localdate().year else "j F Y")


def _aanbod_regel(r: Assortimentregel, basis_url: str) -> str:
    feiten = [_prijs(r.prijs)]
    if r.dagen and len(r.dagen) < 7:
        feiten.append(f"alleen {_dagen(r.dagen)}")
    if r.beschikbaar_vanaf:
        feiten.append(f"vanaf {_datum(r.beschikbaar_vanaf)}")
    if r.beschikbaar_tot:
        feiten.append(f"tot en met {_datum(r.beschikbaar_tot)}")
    feiten = [f for f in feiten if f]
    haakjes = f" ({'; '.join(feiten)})" if feiten else ""
    noot = f": {r.beschrijving}" if r.beschrijving else ""
    return f"- [{r.naam}]({basis_url}{r.url}){haakjes}{noot}"


def als_tekst(
    gegevens: SiteGegevens,
    basis_url: str,
    regels_aanbod: tuple[Assortimentregel, ...] = (),
) -> str:
    """Dezelfde gegevens als platte Markdown voor AI-zoekers (``/llms.txt``, llmstxt.org).

    ``regels_aanbod`` is het hele assortiment (``assortiment``), per categorie; zonder
    assortiment valt hij terug op het aanbod van de homepage. ``basis_url`` is het adres van
    de site zonder slash. Datums en dagen in de actieve taal.
    """
    from django.utils import timezone
    from django.utils.formats import date_format, time_format

    m = gegevens.maker
    regels = [f"# {m.naam}", ""]
    if m.slogan:
        regels += [f"> {m.slogan}", ""]
    if m.over_tekst:
        regels += [m.over_tekst.replace("*", ""), ""]
    if gegevens.volgend_moment:
        v = gegevens.volgend_moment
        sluit = timezone.localtime(v.sluit_om)
        regels += [
            f"Volgende afhaaldag: {date_format(v.datum, 'l j F')}. Bestellen kan tot "
            f"{date_format(sluit, 'l j F')} {time_format(sluit, 'H:i')}.",
            "",
        ]
    if not regels_aanbod:
        regels_aanbod = tuple(
            Assortimentregel(
                r.id, r.naam, r.noot, r.categorie, r.url, r.prijs, (), r.beschikbaar_vanaf, None
            )
            for r in gegevens.aanbod
        )
    if regels_aanbod:
        regels += ["## Aanbod", ""]
        categorie: str | None = None
        for r in regels_aanbod:
            if r.categorie != categorie and any(x.categorie for x in regels_aanbod):
                categorie = r.categorie
                regels += ["", f"### {categorie or 'Overig'}", ""]
            regels.append(_aanbod_regel(r, basis_url))
        regels.append("")
    if gegevens.afhaalpunten:
        regels += ["## Afhalen", ""]
        for a in gegevens.afhaalpunten:
            delen = [d for d in (a.adres, a.openingstijden) if d]
            regels.append(f"- {a.naam}" + (f": {'; '.join(delen)}" if delen else ""))
        regels.append("")
    if gegevens.recensies.score:
        regels += [
            f"Google-score {gegevens.recensies.score} op {gegevens.recensies.aantal} recensies.",
            "",
        ]
    regels.append(f"Bestellen: {basis_url}{m.bestel_url}")
    tekst = "\n".join(regels).strip() + "\n"
    while "\n\n\n" in tekst:
        tekst = tekst.replace("\n\n\n", "\n\n")
    return tekst
