"""De openbare productpagina als één context (docs/features/winkelpaginas.md).

Eén bron per feit (plan, besluit 4): prijs uit ``winkelprijs``, herkomst uit het
leveranciersprofiel, bio-claim uit de certificaten, kennis uit kenmerken, analyses en
vragen, recepten uit de receptkoppeling. Pagina, markup en feed lezen hier allemaal uit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.db.models import Avg, Count, Exists, OuterRef, Prefetch, Q
from django.utils import timezone
from django.utils.translation import gettext

from core.language_dates import taaldatum
from core.models import Tenant
from products.kennis_sjablonen import soort_van, t_typen_tabel
from products.models import PriceCategory, Product, ProductPrice, ProductRating
from products.services.kennis import kenmerken_voor, vragen_voor
from products.services.receptkoppeling import recepten_met
from products.services.slug import zet_slug_vast
from shop.services.homepage_service import winkelprijs
from sourcing.models_certificaat import BioCertificaat
from sourcing.services.analyse import analyses_voor
from sourcing.services.profiel import openbaar_profiel


class NietGevonden(Exception):
    """Geen pagina: onbekend adres, winkelpagina's uit of een verborgen categorie (404)."""


class Verdwenen(Exception):
    """Het product bestond, maar staat niet meer in de winkel (410)."""


@dataclass
class Zak:
    product: Product
    sleutel: str
    label: str
    prijs: Decimal | None
    per_kg: Decimal | None


@dataclass
class Productpagina:
    product: Product
    zakken: list[Zak]
    gekozen: Zak | None
    categorie: Any
    profiel: dict[str, Any] | None
    bio: bool
    certificaat_leverancier: BioCertificaat | None
    certificaat_eigen: BioCertificaat | None
    kenmerken: list[dict[str, str]] = field(default_factory=list)
    analyses: list[dict[str, Any]] = field(default_factory=list)
    vragen: list[dict[str, str]] = field(default_factory=list)
    recepten: list[Product] = field(default_factory=list)
    kennisvragen: list[Any] = field(default_factory=list)
    t_typen: tuple[dict[str, str], ...] = ()
    beoordeling: dict[str, Any] | None = None
    type_nu: str = ""
    herkomst_regel: str = ""
    # Eigen product (geen leverancier) onder het eigen geldige certificaat: telt voor de
    # zoektitel als biologisch. De bio-regel op de pagina blijft bij ``bio`` (met leverancier).
    bio_eigen: bool = False


MIN_BEOORDELINGEN = 3


def beoordeling_van(product: Product) -> dict[str, Any] | None:
    """Gemiddelde sterren en aantal echte beoordelingen (uit de reviewmail), vanaf 3 stemmen.

    Eén query. Alleen het getal, nooit de feedbacktekst: die schreef de klant aan de bakker.
    """
    uit = ProductRating.objects.filter(product=product).aggregate(gem=Avg("stars"), n=Count("id"))
    if not uit["n"] or uit["n"] < MIN_BEOORDELINGEN:
        return None
    gemiddelde = Decimal(str(uit["gem"])).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return {"gemiddelde": gemiddelde, "aantal": uit["n"]}


def herkomst_regel(product: Product, profiel: dict[str, Any] | None) -> str:
    """ "Landgoud, Kloosterburen" uit het profiel, anders het herkomstveld van het product."""
    if profiel:
        return ", ".join(d for d in (profiel["naam"], profiel["plaats"]) if d)
    return product.herkomst


def bron_regel(analyse: dict[str, Any]) -> str:
    """ "SPNA, rapport van 4 september 2026, partij Tarwe B2 van Landgoud." in de actieve taal.

    Vier hele zinnen (met of zonder lab en partij), nooit los geplakte delen (46T028).
    """
    waarden = {
        "lab": analyse["lab"],
        "datum": taaldatum(analyse["rapportdatum"], "j F Y"),  # DE "4. September 2026"
        "partij": analyse["partij"],
        "leverancier": analyse["leverancier"],
    }
    if analyse["lab"] and analyse["partij"]:
        zin = gettext("%(lab)s, rapport van %(datum)s, partij %(partij)s van %(leverancier)s.")
    elif analyse["lab"]:
        zin = gettext("%(lab)s, rapport van %(datum)s van %(leverancier)s.")
    elif analyse["partij"]:
        zin = gettext("rapport van %(datum)s, partij %(partij)s van %(leverancier)s.")
    else:
        zin = gettext("rapport van %(datum)s van %(leverancier)s.")
    return zin % waarden


def zak_sleutel(product: Product) -> str:
    """De waarde in ``?gewicht=``: 1kg, 500g of de variantnaam zonder tekens."""
    gram = product.weight_grams
    if gram:
        return f"{gram // 1000}kg" if gram % 1000 == 0 else f"{gram}g"
    return "".join(c for c in (product.variant_name or product.name).lower() if c.isalnum())[:12]


def _standaardprijs(product: Product, categorie: PriceCategory | None) -> Decimal | None:
    for prijs in product.prices.all():  # geprefetcht, met categorie
        if prijs.category.is_default:
            return winkelprijs(prijs.price, product, categorie)
    return None


def zak_van(product: Product, categorie: PriceCategory | None) -> Zak:
    """Eén zak met de winkelprijs incl btw en de prijs per kilo (zelfde regel als de pagina)."""
    prijs = _standaardprijs(product, categorie)
    per_kg = None
    if prijs is not None and product.weight_grams:
        per_kg = (prijs * 1000 / product.weight_grams).quantize(Decimal("0.01"))
    label = product.variant_name or product.weight_display or product.name
    return Zak(product, zak_sleutel(product), label, prijs, per_kg)


def _prijzen() -> Prefetch[Any]:
    return Prefetch("prices", queryset=ProductPrice.objects.select_related("category"))


def _certificaten(
    tenant: Tenant, supplier_id: int | None, dag: date
) -> dict[int | None, BioCertificaat]:
    """Per houder het geldende certificaat met de langste looptijd, in één query."""
    houders: list[int | None] = [None] if supplier_id is None else [None, supplier_id]
    geldig: dict[int | None, BioCertificaat] = {}
    rijen = BioCertificaat.objects.for_tenant(tenant).filter(
        geldig_van__lte=dag, geldig_tot__gte=dag
    )
    for cert in rijen:
        if cert.supplier_id in houders:
            huidig = geldig.get(cert.supplier_id)
            if huidig is None or cert.geldig_tot > huidig.geldig_tot:
                geldig[cert.supplier_id] = cert
    return geldig


def _laad_product(tenant: Tenant, slug: str) -> Product:
    product: Product | None = (
        Product.objects.for_tenant(tenant)
        .filter(slug=slug, parent__isnull=True, is_shipping_fee=False)
        .select_related("supplier", "vat_category", "tenant")
        .prefetch_related(
            _prijzen(),
            Prefetch(
                "variants",
                queryset=Product.objects.filter(tenant=tenant, is_active=True, is_archived=False)
                .select_related("vat_category")
                .order_by("display_order", "weight_grams", "id")
                .prefetch_related(_prijzen()),
            ),
            "categories",
            "kenmerken",
            "vragen",
        )
        .first()
    )
    if product is None:
        raise NietGevonden
    return product


def alleen_zakelijk(tenant: Tenant) -> Q:
    """Producten die alleen zakelijke klanten kunnen bestellen; die krijgen geen winkelpagina.

    Zelfde regel als de webshop: de klant ziet wat in zijn prijscategorie beschikbaar is. Een
    product met een beschikbare prijs voor zakelijke klanten maar niet voor de
    standaardcategorie (ook niet via een actieve variant) is niet voor iedere bezoeker. Een
    product zonder enige beschikbare prijs houdt zijn pagina ("Nu niet leverbaar").
    """
    beschikbaar = ProductPrice.objects.filter(category__tenant=tenant, is_available=True)

    def heeft(prijzen: Any) -> Q:
        eigen = Exists(prijzen.filter(product=OuterRef("pk")))
        variant = Exists(prijzen.filter(product__parent=OuterRef("pk"), product__is_active=True))
        return Q(eigen) | Q(variant)

    digitaal_met_pdf = Q(is_digitaal=True) & ~Q(download_bestand="")
    return (
        heeft(beschikbaar.filter(category__is_default=False))
        & ~heeft(beschikbaar.filter(category__is_default=True))
        & ~digitaal_met_pdf
    )


def _is_alleen_zakelijk(product: Product) -> bool:
    """``alleen_zakelijk`` op het geladen product, uit de al geprefetchte prijzen."""
    if product.is_digitaal and product.download_bestand:
        return False
    prijzen = [p for p in product.prices.all() if p.is_available]
    for variant in product.variants.all():
        prijzen += [p for p in variant.prices.all() if p.is_available]
    standaard = any(p.category.is_default for p in prijzen)
    return bool(prijzen) and not standaard


def _controleer_zichtbaar(tenant: Tenant, product: Product) -> list[Any]:
    """De actieve categorieen; gooit Verdwenen of NietGevonden als de pagina weg moet."""
    categorieen = [c for c in product.categories.all() if c.is_active]
    if categorieen and all(c.hide_products_from_webshop for c in categorieen):
        raise NietGevonden
    if not product.is_active or product.is_archived or product.hide_from_webshop:
        raise Verdwenen
    if not Product.objects.for_tenant(tenant).filter(pk=product.pk).visible_for_customer().exists():
        raise Verdwenen
    if _is_alleen_zakelijk(product):
        raise NietGevonden
    return categorieen


def _zakken(tenant: Tenant, product: Product, gewicht: str) -> tuple[list[Zak], Zak | None]:
    standaard = PriceCategory.objects.filter(tenant=tenant, is_default=True).first()
    varianten = list(product.variants.all())
    zakken = (
        [zak_van(v, standaard) for v in varianten] if varianten else [zak_van(product, standaard)]
    )
    gekozen = next((z for z in zakken if z.sleutel == gewicht), zakken[0] if zakken else None)
    return zakken, gekozen


def bouw_productpagina(tenant: Tenant, slug: str, gewicht: str = "") -> Productpagina:
    """Alles voor ``/winkel/<slug>/``; gooit NietGevonden of Verdwenen."""
    if not tenant.winkelpaginas_aan:
        raise NietGevonden
    product = _laad_product(tenant, slug)
    categorieen = _controleer_zichtbaar(tenant, product)
    zet_slug_vast(product)  # gepubliceerd: het adres verandert niet meer bij hernoemen
    zakken, gekozen = _zakken(tenant, product, gewicht)
    certs = _certificaten(tenant, product.supplier_id, timezone.localdate())
    cert_leverancier = certs.get(product.supplier_id) if product.supplier_id else None
    cert_eigen = certs.get(None)
    bio = bool(product.biologisch and cert_leverancier and cert_eigen)
    kenmerken = kenmerken_voor(product)
    profiel = openbaar_profiel(product.supplier)
    analyses = [{**a, "bron_regel": bron_regel(a)} for a in analyses_voor(product)]
    return Productpagina(
        product=product,
        zakken=zakken,
        gekozen=gekozen,
        categorie=categorieen[0] if categorieen else None,
        profiel=profiel,
        bio=bio,
        certificaat_leverancier=cert_leverancier if bio else None,
        certificaat_eigen=cert_eigen if bio else None,
        kenmerken=kenmerken,
        analyses=analyses,
        vragen=vragen_voor(product),
        recepten=list(recepten_met(product)),
        kennisvragen=list(product.kennisvragen.filter(gepubliceerd=True, tenant=tenant)),
        t_typen=t_typen_tabel(soort_van([c.name for c in categorieen])),
        type_nu=next((k["waarde"] for k in kenmerken if k["sleutel"].lower() == "type"), ""),
        herkomst_regel=herkomst_regel(product, profiel),
        beoordeling=beoordeling_van(product),
        bio_eigen=bool(product.biologisch and not product.supplier_id and cert_eigen),
    )
