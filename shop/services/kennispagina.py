"""Kennispagina's van de winkel (docs/features/winkelpaginas.md, "Kennispagina's").

Twee pagina's uit dezelfde velden als de productpagina's, zodat er niets apart onderhouden hoeft:
"Bloemtypen vergeleken" (de T-typentabel met per type de eigen bloem en meel, via het kenmerk
Type) en "Oogst <jaar>, gemeten" (de analyses van dat jaar met uitleg per meting). Alleen
zichtbare producten van deze bakkerij; zonder winkelpagina's geen kennispagina's.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any

from django.db.models import Prefetch
from django.utils.translation import override

from customers.models_verkooppunt import Verkooppunt
from products.kennis_sjablonen import METINGEN, T_TYPEN
from products.models import Kenmerk, Product
from shop.services.bloemkiezer import KEUZES
from shop.services.kennisartikelen import slugs_in_sitemap as artikel_slugs
from shop.services.kennisvragen import slugs_in_sitemap
from shop.services.productpagina import NietGevonden, bron_regel
from shop.services.winkeloverzicht import zichtbare_producten
from sourcing.models_analyse import Analyse

if TYPE_CHECKING:
    from core.models import Tenant


@dataclass
class Typerij:
    frans: str
    duits: str
    italiaans: str
    omschrijving: str
    producten: list[Product] = field(default_factory=list)


@dataclass
class Bloemtypen:
    rijen: list[Typerij]
    recepten: list[Product]

    @property
    def producten(self) -> list[Product]:
        return [p for r in self.rijen for p in r.producten]


@dataclass
class Meting:
    analyse: Analyse
    product: Product | None
    bron: str
    waarden: list[dict[str, str]]


@dataclass
class Oogst:
    jaar: int
    metingen: list[Meting]
    uitleg: list[dict[str, str]]
    laatste: date | None


def _aan(tenant: Tenant) -> None:
    if not tenant.winkelpaginas_aan:
        raise NietGevonden


def bloemtypen(tenant: Tenant) -> Bloemtypen:
    """De T-typentabel met per type de zichtbare producten van dit type; 404 zonder één."""
    _aan(tenant)
    types = Prefetch("kenmerken", queryset=Kenmerk.objects.filter(sleutel__iexact="type"))
    recepten = Prefetch(
        "in_recepten",
        queryset=Product.objects.filter(
            tenant=tenant, is_digitaal=True, is_active=True, is_archived=False
        ).order_by("name"),
    )
    per_type: dict[str, list[Product]] = {}
    for product in (
        zichtbare_producten(tenant).prefetch_related(types, recepten).order_by("name", "pk")
    ):
        for kenmerk in product.kenmerken.all():
            per_type.setdefault(kenmerk.waarde.strip().upper(), []).append(product)
    rijen = [Typerij(**r, producten=per_type.get(r["frans"].upper(), [])) for r in T_TYPEN]
    if not any(r.producten for r in rijen):
        raise NietGevonden
    gezien: dict[int, Product] = {}
    for rij in rijen:
        for product in rij.producten:
            for recept in product.in_recepten.all():
                if recept.slug:
                    gezien.setdefault(recept.pk, recept)
    return Bloemtypen(rijen, sorted(gezien.values(), key=lambda r: r.name))


def _meting(analyse: Analyse, zichtbaar: dict[int, Product]) -> Meting:
    lijst = {
        "lab": analyse.lab,
        "rapportdatum": analyse.rapportdatum,
        "partij": analyse.partij,
        "leverancier": analyse.supplier.publieke_naam,
    }
    waarden = [
        {"sleutel": w.sleutel, "waarde": w.waarde, "eenheid": w.eenheid}
        for w in analyse.waarden.all()
    ]
    product = zichtbaar.get(analyse.product_id) if analyse.product_id else None
    with override("nl"):  # kennispagina's zijn eigen inhoud en blijven NL (besluit 2a)
        bron = bron_regel(lijst)
    return Meting(analyse, product, bron, waarden)


def oogst(tenant: Tenant, jaar: int) -> Oogst:
    """De analyses van dit oogstjaar met uitleg per meting; leeg mag (nette tekst)."""
    _aan(tenant)
    analyses = list(
        Analyse.objects.filter(tenant_id=tenant.pk, oogstjaar=jaar)
        .select_related("supplier")
        .prefetch_related("waarden")
        .order_by("supplier__name", "partij", "pk")
    )
    ids = [a.product_id for a in analyses if a.product_id]
    zichtbaar = {p.pk: p for p in zichtbare_producten(tenant).filter(pk__in=ids)} if ids else {}
    metingen = [_meting(a, zichtbaar) for a in analyses]
    sleutels = {w["sleutel"].lower() for m in metingen for w in m.waarden}
    uitleg = [{"sleutel": k, "tekst": t} for k, t in METINGEN.items() if k.lower() in sleutels]
    laatste = max((a.rapportdatum for a in analyses), default=None)
    return Oogst(jaar, metingen, uitleg, laatste)


def recepten_met_inhoud(tenant: Tenant) -> list[Product]:
    """Zichtbare recepten met receptinhoud, voor de links vanaf de rekenhulp (één query)."""
    return list(
        Product.objects.for_tenant(tenant)
        .filter(is_digitaal=True, is_active=True, is_archived=False, hide_from_webshop=False)
        .exclude(recept_inhoud={})
        .exclude(slug="")
        .order_by("name")
    )


def kennis_in_sitemap(tenant: Tenant) -> list[tuple[str, Any]]:
    """Kennispagina's voor de sitemap: bloemtypen, oogstjaren met analyses, rekenhulp."""
    uit: list[tuple[str, Any]] = []
    try:
        bloemtypen(tenant)
        uit.append(("bloemtypen", None))
    except NietGevonden:
        pass
    jaren = (
        Analyse.objects.filter(tenant_id=tenant.pk)
        .values_list("oogstjaar", flat=True)
        .distinct()
        .order_by("-oogstjaar")
    )
    uit += [("oogst", jaar) for jaar in jaren]
    uit.append(("watertemperatuur", None))
    if Verkooppunt.objects.for_tenant(tenant).filter(openbaar=True).exists():
        uit.append(("verkooppunten", None))
    uit += [("artikel", slug) for slug in artikel_slugs(tenant)]
    if vragen := slugs_in_sitemap(tenant):
        uit.append(("vragen", None))
        uit += [("vraag", slug) for slug in vragen]
    if uit[0][0] == "bloemtypen":  # getypte producten: dan heeft de bloemkiezer inhoud
        uit.append(("bloemkiezer", None))
        uit += [("bloemkiezer-keuze", k.slug) for k in KEUZES]
    return uit
