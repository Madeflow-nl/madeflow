"""Bloemkiezer: welke bloem of welk meel voor wat je wilt bakken (docs/features/winkelpaginas.md).

Zeven keuzes, elk met een eigen vindbare pagina (``/winkel/bloemkiezer/<keuze>/``) en dezelfde
inhoud in het venster van de webshop. Het advies is vaste tekst per keuze; welke producten erbij
horen volgt uit de data: de kenmerken Graan en Type (``products.services.kennis``), alleen
zichtbare producten van deze bakkerij. Recepten komen uit de receptcategorie in de
receptinhoud. Een keuze zonder passend product toont een nette lege staat.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING

from django.core.cache import cache
from django.db.models import Prefetch

from products.models import Kenmerk, PriceCategory, Product, ProductPrice
from shop.services.productpagina import NietGevonden, zak_van
from shop.services.winkeloverzicht import zichtbare_producten

if TYPE_CHECKING:
    from core.models import Tenant


@dataclass(frozen=True)
class Keuze:
    slug: str
    naam: str
    vraag: str
    kort: str
    advies: str
    waarom: str
    # (graan, type): graan leeg = elk graan
    past: tuple[tuple[str, str], ...]
    receptcategorie: str = ""
    # Alleen recepten met een van deze woorden in de naam (leeg = de hele receptcategorie).
    recept_woorden: tuple[str, ...] = ()
    # Slug van het product (brood of recept) waarvan de foto op de keuzetegel staat.
    beeld: str = ""
    # De vraag met "biologisch(e)", alleen als de producten bij het advies bio mogen heten.
    vraag_bio: str = ""


KEUZES: tuple[Keuze, ...] = (
    Keuze(
        slug="wit-brood",
        beeld="zondagsbrood",
        naam="Wit brood",
        vraag="Welke bloem voor wit brood?",
        vraag_bio="Welke biologische bloem voor wit brood?",
        kort="Luchtig, met een dunne korst",
        advies=(
            "Tarwebloem rond T55. Wil je meer smaak, vervang dan een tiende door volkorenmeel."
        ),
        waarom=(
            "Hoe witter de bloem, hoe luchtiger het kruim en hoe dunner de korst. Een beetje "
            "volkoren geeft smaak zonder dat het brood zwaar wordt."
        ),
        past=(("tarwe", "T55"),),
        receptcategorie="Brood",
    ),
    Keuze(
        slug="volkoren",
        beeld="masteluin",
        naam="Volkoren brood",
        vraag="Welk meel voor volkorenbrood?",
        vraag_bio="Welk biologisch meel voor volkorenbrood?",
        kort="De hele korrel",
        advies=(
            "Volkorenmeel, T150: de hele korrel. Ben je het nog niet gewend, begin dan met de "
            "helft volkoren en de helft bloem."
        ),
        waarom=(
            "Volkoren neemt meer water op en rijst minder hoog. Geef het deeg wat meer water en "
            "laat meel en water eerst een half uur staan voordat je kneedt. Volkorenbrood mag "
            "het pas heten als al het meel volkoren is."
        ),
        past=(("", "T150"),),
        receptcategorie="Brood",
    ),
    Keuze(
        slug="speltbrood",
        beeld="liberte-spelt",
        naam="Speltbrood",
        vraag="Welk meel voor speltbrood?",
        vraag_bio="Welk biologisch meel voor speltbrood?",
        kort="Nootachtig, met een zachte kruim",
        advies=(
            "Speltbloem, of half speltbloem en half volkoren speltmeel. Kneed korter dan bij "
            "tarwe en houd het deeg iets steviger."
        ),
        waarom=(
            "Spelt heeft zwakker gluten dan tarwe: kneed je te lang, dan scheurt het deeg. Kort "
            "kneden en een iets steviger deeg geven een mooi gerezen brood met de nootachtige "
            "smaak van spelt."
        ),
        past=(("spelt", "T65"), ("spelt", "T150")),
        receptcategorie="Brood",
        recept_woorden=("spelt",),
    ),
    Keuze(
        slug="desembrood",
        beeld="bon-chou",
        naam="Desembrood",
        vraag="Welke bloem voor desembrood?",
        vraag_bio="Welke biologische bloem voor desembrood?",
        kort="Tarwebloem met een rogge-desem",
        advies=(
            "Neem witte tarwebloem rond T55 met genoeg eiwit, en voed je desem met volkoren "
            "roggemeel. De bloem geeft het luchtige kruim, de rogge de smaak en het leven in je "
            "desem."
        ),
        waarom=(
            "Een desembrood rijst lang. Daarvoor heb je sterk gluten nodig, en dat zit in bloem "
            "met 12 tot 13 procent eiwit. Volkoren rogge zit vol gisten en melkzuurbacteriën: "
            "daarom voeden we de desem daarmee."
        ),
        past=(("tarwe", "T55"), ("rogge", "T150")),
        receptcategorie="Brood",
    ),
    Keuze(
        slug="pizza",
        beeld="baguette-de-seigle",
        naam="Pizzadeeg",
        vraag="Welke bloem voor pizza?",
        vraag_bio="Welke biologische bloem voor pizza?",
        kort="Dun en knapperig",
        advies=(
            "Tarwebloem rond T55. De Italiaanse tipo 00 is fijner, maar met een goede T55 bak je "
            "net zo goed een pizza."
        ),
        waarom=(
            "Een pizzadeeg wil rekbaar zijn zonder terug te veren. Laat het een nacht in de "
            "koelkast rijzen: dan wordt het soepel en krijg je een luchtige rand."
        ),
        past=(("tarwe", "T55"),),
    ),
    Keuze(
        slug="koek-en-gebak",
        beeld="gevulde-speculaas",
        naam="Koek en gebak",
        vraag="Welke bloem voor koek en gebak?",
        vraag_bio="Welke biologische bloem voor koek en gebak?",
        kort="Mals, zonder taai deeg",
        advies="Speltbloem of tarwebloem, en roer in plaats van kneden.",
        waarom=(
            "Bij koek wil je geen sterk gluten, dan wordt het taai. Speltbloem geeft een brosse, "
            "malse koek. Roeren in plaats van kneden, zoals bij onze speculaas."
        ),
        past=(("spelt", "T65"), ("tarwe", "T55")),
        receptcategorie="Koek",
    ),
    Keuze(
        slug="desem-onderhouden",
        beeld="desem-opstarten-recept",
        naam="Desem onderhouden",
        vraag="Welk meel om je desem te voeden?",
        vraag_bio="Welk biologisch meel om je desem te voeden?",
        kort="Je starter gezond houden",
        advies="Volkoren roggemeel en water, half om half.",
        waarom=(
            "Volkoren rogge zit vol leven, eigen suikers en enzymen. Daarmee blijft je desem "
            "actief, ook als hij een paar dagen in de koelkast staat."
        ),
        past=(("rogge", "T150"),),
        receptcategorie="Desem",
    ),
)
_PER_SLUG = {k.slug: k for k in KEUZES}


@dataclass
class Advies:
    keuze: Keuze
    producten: list[tuple[Product, Decimal | None, bool]] = field(default_factory=list)
    recepten: list[Product] = field(default_factory=list)
    beeld: Product | None = None  # het brood van de keuzetegel (Keuze.beeld)

    @property
    def foto(self) -> str | None:
        """Broodfoto op de keuzetegel; zonder beeld de foto van het eerste aanbevolen meel."""
        if self.beeld is not None and self.beeld.image:
            return self.beeld.image_small_url
        return next((p.image_small_url for p, _, _ in self.producten if p.image), None)


def keuze_van(slug: str) -> Keuze:
    keuze = _PER_SLUG.get(slug)
    if keuze is None:
        raise NietGevonden
    return keuze


def _kenmerken(product: Product) -> dict[str, str]:
    return {k.sleutel.lower(): k.waarde.strip().lower() for k in product.kenmerken.all()}


def _past(kenmerken: dict[str, str], keuze: Keuze) -> int | None:
    """Volgorde in de keuze (eerste regel eerst), of None als het product niet past."""
    for i, (graan, soort) in enumerate(keuze.past):
        if kenmerken.get("type") == soort.lower() and (
            not graan or kenmerken.get("graan") == graan
        ):
            return i
    return None


def _producten(tenant: Tenant) -> list[Product]:
    prijzen = Prefetch("prices", queryset=ProductPrice.objects.select_related("category"))
    varianten = Prefetch(
        "variants",
        queryset=Product.objects.filter(tenant=tenant, is_active=True, is_archived=False)
        .order_by("display_order", "weight_grams", "id")
        .prefetch_related(prijzen),
    )
    typen = Prefetch(
        "kenmerken", queryset=Kenmerk.objects.filter(sleutel__in=["Type", "Graan", "type", "graan"])
    )
    return list(
        zichtbare_producten(tenant)
        .filter(kenmerken__sleutel__iexact="type")
        .distinct()
        .prefetch_related(prijzen, varianten, typen)
        .order_by("name", "pk")
    )


def _recepten(tenant: Tenant) -> list[Product]:
    return list(
        Product.objects.for_tenant(tenant)
        .filter(is_digitaal=True, is_active=True, is_archived=False, hide_from_webshop=False)
        .exclude(recept_inhoud={})
        .exclude(slug="")
        .order_by("name")
    )


def _recept_past(recept: Product, keuze: Keuze) -> bool:
    if not keuze.receptcategorie or recept.recept_inhoud.get("categorie") != keuze.receptcategorie:
        return False
    naam = recept.name.lower()
    return not keuze.recept_woorden or any(w in naam for w in keuze.recept_woorden)


def bloemadvies(tenant: Tenant) -> list[Advies]:
    """Alle keuzes met hun producten (laagste prijs, meerdere zakken) en recepten."""
    if not tenant.winkelpaginas_aan:
        raise NietGevonden
    standaard = PriceCategory.objects.filter(tenant=tenant, is_default=True).first()
    producten = _producten(tenant)
    recepten = _recepten(tenant)
    beelden = {
        p.slug: p
        for p in Product.objects.for_tenant(tenant).filter(
            slug__in=[k.beeld for k in KEUZES if k.beeld], is_archived=False
        )
    }
    adviezen = []
    for keuze in KEUZES:
        passend: list[tuple[int, Product]] = []
        for product in producten:
            plek = _past(_kenmerken(product), keuze)
            if plek is not None:
                passend.append((plek, product))
        regels: list[tuple[Product, Decimal | None, bool]] = []
        for _, product in sorted(passend, key=lambda x: (x[0], x[1].name)):
            zakken = [zak_van(v, standaard) for v in product.variants.all()] or [
                zak_van(product, standaard)
            ]
            bedragen = [z.prijs for z in zakken if z.prijs is not None]
            regels.append((product, min(bedragen) if bedragen else None, len(bedragen) > 1))
        bij = [r for r in recepten if _recept_past(r, keuze)]
        adviezen.append(Advies(keuze, regels, bij, beelden.get(keuze.beeld)))
    return adviezen


def bloemadvies_voor(tenant: Tenant, slug: str) -> Advies:
    keuze = keuze_van(slug)
    return next(a for a in bloemadvies(tenant) if a.keuze == keuze)


def heeft_bloemkiezer(tenant: Tenant) -> bool:
    """Alleen tonen als er minstens één getypt meel- of bloemproduct is (één query)."""
    return bool(
        tenant.winkelpaginas_aan
        and zichtbare_producten(tenant).filter(kenmerken__sleutel__iexact="type").exists()
    )


KNOPFOTO_SECONDEN = 600


def knopfoto(tenant: Tenant) -> str | None:
    """Foto van een meel voor het bloemkiezer-knopje; per bakkerij tien minuten bewaard.

    Het knopje staat op elke webshoppagina, dus hooguit één query per tien minuten. Leeg
    (geen getypt meel met foto) = het knopje zonder plaatje.
    """
    sleutel = f"bloemkiezer:knopfoto:{tenant.pk}"
    bewaard = cache.get(sleutel)
    if bewaard is not None:
        return str(bewaard) or None
    product = (
        zichtbare_producten(tenant)
        .filter(kenmerken__sleutel__iexact="type")
        .exclude(image="")
        .exclude(image__isnull=True)
        .order_by("name", "pk")
        .first()
    )
    url = (product.image_small_url or "") if product else ""
    cache.set(sleutel, url, KNOPFOTO_SECONDEN)
    return url or None
