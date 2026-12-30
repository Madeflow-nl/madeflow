"""Winkeloverzicht en categoriepagina's (docs/features/winkelpaginas.md, "Overzicht").

``/winkel/`` toont de categorieen met producten, ``/winkel/<categorie>/`` de producten van
één categorie, 24 per pagina. Een kaart toont foto, naam, korte tekst en "vanaf"-prijs, uit
dezelfde prijsregel als de productpagina.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from django.core.paginator import Page, Paginator
from django.db.models import Prefetch, QuerySet

from core.models import Tenant
from core.templatetags.core_tags import bedrag
from products.models import PriceCategory, Product, ProductCategory, ProductPrice
from products.services.naam_afbreken import naam_met_afbreekpunten
from shop.services.homepage_service import winkelprijs
from shop.services.productpagina import NietGevonden, alleen_zakelijk

PER_PAGINA = 24


@dataclass
class Kaart:
    product: Product
    vanaf: bool
    prijs: Decimal | None
    keuze: bool = False  # meer dan één zak: de knop zegt "Kies", net als in het assortiment
    kilo: str = ""  # "500 g · € 6,90/kg", leeg zonder gewicht

    @property
    def naam_afbreek(self) -> str:
        """De naam met zachte afbreekpunten, net als de kaart in het assortiment."""
        return naam_met_afbreekpunten(self.product.name)


def _prijzen() -> Prefetch[Any]:
    return Prefetch("prices", queryset=ProductPrice.objects.select_related("category"))


def zichtbare_producten(tenant: Tenant) -> QuerySet[Product]:
    """Hoofdproducten met een eigen pagina die iedere bezoeker mag zien en bestellen."""
    qs: QuerySet[Product] = (
        Product.objects.for_tenant(tenant)
        .filter(
            parent__isnull=True,
            slug__isnull=False,
            is_active=True,
            is_archived=False,
            is_shipping_fee=False,
            hide_from_webshop=False,
        )
        .exclude(alleen_zakelijk(tenant))
        .visible_for_customer()
    )
    return qs


def winkelpagina_ids(tenant: Tenant) -> frozenset[int]:
    """Id's van de producten met een eigen winkelpagina; leeg (zonder query) als die uit staan.

    Eén query per catalogusverzoek, zodat de quick view alleen linkt waar de pagina bestaat
    (ADR-0016): geen link naar een 404 voor alleen-zakelijk of een seizoensproduct.
    """
    # audit: geen gebruikersactie - leest welke producten een pagina hebben
    if not tenant.winkelpaginas_aan:
        return frozenset()
    return frozenset(zichtbare_producten(tenant).values_list("pk", flat=True))


def zichtbare_categorieen(tenant: Tenant) -> QuerySet[ProductCategory]:
    """Actieve webshopcategorieen met minstens één zichtbaar product."""
    qs: QuerySet[ProductCategory] = (
        ProductCategory.objects.for_tenant(tenant)
        .filter(is_active=True, show_in_webshop=True, hide_products_from_webshop=False)
        .filter(products__in=zichtbare_producten(tenant))
        .distinct()
        .order_by("display_order", "name")
    )
    return qs


def _gewicht_tekst(gram: int) -> str:
    if gram >= 1000:
        return f"{gram / 1000:g}".replace(".", ",") + " kg"
    return f"{gram} g"


def _kilo(bron: Product, product: Product, enige: bool) -> tuple[int | None, str]:
    """Gewicht van de goedkoopste zak; bij één variant mag die het gewicht van het product lenen."""
    gram = bron.weight_grams or (product.weight_grams if enige else None)
    tekst = bron.weight_display or (product.weight_display if enige else "")
    return gram, tekst


def _laagste_prijs(
    product: Product, standaard: PriceCategory | None
) -> tuple[bool, Decimal | None, str]:
    """(vanaf, prijs, kilo): de goedkoopste zak, of de eigen prijs zonder varianten.

    Zelfde regels als de kaart in het assortiment (``kaartPrijs`` in products-page.js,
    ``kilo`` in winkel-rijen.js): "Vanaf" alleen als de zakken verschillend kosten, en de
    kiloprijs ("500 g · € 6,90/kg") alleen met een gewicht in grammen.
    """
    varianten = list(product.variants.all())
    bronnen = varianten or [product]
    geprijsd: list[tuple[Decimal, Product]] = []
    for bron in bronnen:
        for regel in bron.prices.all():
            if regel.category.is_default:
                prijs = winkelprijs(regel.price, bron, standaard)
                if prijs is not None:
                    geprijsd.append((prijs, bron))
    if not geprijsd:
        return len(bronnen) > 1, None, ""
    laagste, bron = min(geprijsd, key=lambda paar: paar[0])
    vanaf = len({prijs for prijs, _ in geprijsd}) > 1
    gram, tekst = _kilo(bron, product, len(varianten) <= 1)
    if not gram:
        return vanaf, laagste, ""
    # Kilobedrag in de paginataal (46T023, notatie 46C002), zoals kilo() in winkel-rijen.js;
    # NL blijft "€ 6,90". Gewicht en "/kg" blijven zoals de bakker en de JS ze tonen.
    per_kg = bedrag(laagste * 1000 / gram)
    return vanaf, laagste, f"{tekst or _gewicht_tekst(gram)} \u00b7 {per_kg}/kg"


def kaarten(tenant: Tenant, producten: list[Product]) -> list[Kaart]:
    standaard = PriceCategory.objects.filter(tenant=tenant, is_default=True).first()
    uit = []
    for product in producten:
        vanaf, prijs, kilo = _laagste_prijs(product, standaard)
        keuze = len(product.variants.all()) > 1
        uit.append(Kaart(product=product, vanaf=vanaf, prijs=prijs, keuze=keuze, kilo=kilo))
    return uit


def _met_prijzen(qs: QuerySet[Product], tenant: Tenant) -> QuerySet[Product]:
    return qs.select_related("vat_category").prefetch_related(
        _prijzen(),
        Prefetch(
            "variants",
            queryset=Product.objects.filter(tenant=tenant, is_active=True, is_archived=False)
            .select_related("vat_category")
            .prefetch_related(_prijzen()),
        ),
    )


def categoriepagina(
    tenant: Tenant, slug: str, paginanummer: int = 1
) -> tuple[ProductCategory, Page[Product], list[Kaart]]:
    """De categorie met één pagina producten; NietGevonden als die er niet is."""
    if not tenant.winkelpaginas_aan:
        raise NietGevonden
    categorie = (
        ProductCategory.objects.for_tenant(tenant)
        .filter(slug=slug, is_active=True, show_in_webshop=True, hide_products_from_webshop=False)
        .first()
    )
    if categorie is None:
        raise NietGevonden
    qs = _met_prijzen(zichtbare_producten(tenant).filter(categories=categorie), tenant).order_by(
        "webshop_order", "name"
    )
    pagina = Paginator(qs, PER_PAGINA).get_page(paginanummer)
    return categorie, pagina, kaarten(tenant, list(pagina.object_list))


PER_CATEGORIE_IN_OVERZICHT = 4


def overzicht(
    tenant: Tenant, per_rij: int | None = PER_CATEGORIE_IN_OVERZICHT
) -> list[tuple[ProductCategory, list[Kaart]]]:
    """Per zichtbare categorie de eerste ``per_rij`` kaarten (``None``: alle, voor de schuifrij
    in het webshopjasje), met een vast aantal queries."""
    if not tenant.winkelpaginas_aan:
        raise NietGevonden
    categorieen = list(zichtbare_categorieen(tenant))
    ids = {c.pk for c in categorieen}
    producten = list(
        _met_prijzen(zichtbare_producten(tenant).filter(categories__in=ids), tenant)
        .prefetch_related("categories")
        .distinct()
        .order_by("webshop_order", "name")
    )
    per_categorie: dict[int, list[Product]] = {c.pk: [] for c in categorieen}
    for product in producten:
        for categorie in product.categories.all():
            rij = per_categorie.get(categorie.pk)
            if rij is not None and (per_rij is None or len(rij) < per_rij):
                rij.append(product)
    alle_kaarten = {k.product.pk: k for k in kaarten(tenant, producten)}
    return [(c, [alle_kaarten[p.pk] for p in per_categorie[c.pk]]) for c in categorieen]


VERWANT_AANTAL = 3


def verwant(tenant: Tenant, product: Product, categorie: ProductCategory | None) -> list[Kaart]:
    """Uit hetzelfde schap: andere zichtbare producten uit dezelfde categorie."""
    if categorie is None:
        return []
    qs = (
        zichtbare_producten(tenant)
        .filter(categories=categorie)
        .exclude(pk=product.pk)
        .order_by("webshop_order", "name")
    )
    return kaarten(tenant, list(_met_prijzen(qs, tenant)[:VERWANT_AANTAL]))
