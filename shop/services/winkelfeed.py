"""Productfeed voor Google en Microsoft Merchant Center (docs/features/winkelpaginas.md, "Feed").

Eén regel per zak die per post kan, met een prijs boven nul en een echte productfoto (een
placeholder keurt Merchant Center af). Prijs, prijs per kilo en adres komen uit dezelfde regels
als de productpagina (``zak_van``), de verzendkosten uit de checkout (``Verzendbeleid``). Het
retourbeleid staat in Merchant Center zelf en in de markup, niet per regel.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET  # noqa: S405 - alleen schrijven, nooit parsen
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db.models import Prefetch
from django.urls import reverse
from django.utils import timezone
from django.utils.html import strip_tags

from products.kennis_sjablonen import soort_van
from products.models import PriceCategory, Product, ProductPrice
from shop.seo import voorbestelbaar_vanaf
from shop.services.productpagina import Zak, zak_van
from shop.services.winkel_toegang import bestel_basis, canonieke_basis_voor_tenant
from shop.services.winkeloverzicht import zichtbare_producten
from shop.services.winkelverzending import LAND, laad_verzendbeleid
from sourcing.services.bio_claim import bio_houders

if TYPE_CHECKING:
    from core.models import Tenant

# Google-productcategorie per productsoort (de Engelse taxonomie, die Merchant Center overal leest).
GOOGLE_CATEGORIE: dict[str, str] = {
    "meel": "Food, Beverages & Tobacco > Food Items > Cooking & Baking Ingredients > Flours",
    "koffie": "Food, Beverages & Tobacco > Beverages > Coffee",
    "zaden_noten": "Food, Beverages & Tobacco > Food Items > Nuts & Seeds",
    "gereedschap": "Home & Garden > Kitchen & Dining > Kitchen Tools & Utensils",
}


@dataclass
class Regel:
    id: str
    groep: str
    titel: str
    beschrijving: str
    link: str
    foto: str
    prijs: Decimal
    verzending: Decimal
    gram: int | None
    categorie: str
    merk: str
    vanaf: date | None = None


def _bio_leveranciers(tenant: Tenant) -> set[int]:
    """Leveranciers met een geldig certificaat vandaag; leeg zonder eigen certificaat (één query)."""
    return {h for h in bio_houders(tenant.pk) if h is not None}


def titel(product: Product, zak: Zak, bio: bool) -> str:
    """ "Bio Tarwebloem Lennox 5 kg": bio vooraan als dat mag, de zak erachter als die er niet in staat."""
    naam = product.name
    if zak.label and zak.label.lower() not in naam.lower():
        naam = f"{naam} {zak.label}"
    if bio and "bio" not in naam.lower():
        naam = f"Bio {naam}"  # naam ongewijzigd, "Bio Colombia" en niet "Bio colombia"
    return naam[:150]


def _producten(tenant: Tenant) -> list[Product]:
    prijzen = Prefetch("prices", queryset=ProductPrice.objects.select_related("category"))
    varianten = Prefetch(
        "variants",
        queryset=Product.objects.filter(tenant=tenant, is_active=True, is_archived=False)
        .order_by("display_order", "weight_grams", "id")
        .prefetch_related(prijzen),
    )
    qs = (
        zichtbare_producten(tenant)
        .filter(niet_per_post=False)
        .exclude(image="")
        .exclude(image__isnull=True)
        .prefetch_related(prijzen, varianten, "categories")
        .order_by("name", "pk")
    )
    return list(qs)


def feedregels(tenant: Tenant) -> list[Regel]:
    """Alle regels van de feed voor deze tenant, in een vast aantal queries."""
    standaard = PriceCategory.objects.filter(tenant=tenant, is_default=True).first()
    beleid = laad_verzendbeleid(tenant)
    bio_ok = _bio_leveranciers(tenant)
    basis = canonieke_basis_voor_tenant(tenant)
    fotobasis = bestel_basis(tenant)
    regels: list[Regel] = []
    for product in _producten(tenant):
        soort = soort_van([c.name for c in product.categories.all()]) or ""
        bio = bool(product.biologisch and product.supplier_id in bio_ok)
        adres = f"{basis}{reverse('shop-winkel-product', args=[product.slug], urlconf='shop.urls')}"
        tekst = strip_tags(product.effective_long_description).strip()[:5000]
        zakken = [zak_van(v, standaard) for v in product.variants.all()] or [
            zak_van(product, standaard)
        ]
        for zak in zakken:
            if zak.prijs is None or zak.prijs <= 0:
                continue
            verzending = beleid.kosten(product, zak.product, zak.prijs)
            if verzending is None:
                continue
            regels.append(
                Regel(
                    id=zak.product.sku or str(zak.product.pk),
                    groep=(product.sku or str(product.pk)) if len(zakken) > 1 else "",
                    titel=titel(product, zak, bio),
                    beschrijving=tekst or product.name,
                    link=f"{adres}?gewicht={zak.sleutel}" if len(zakken) > 1 else adres,
                    foto=f"{fotobasis}{product.image.url}",
                    prijs=zak.prijs,
                    verzending=verzending,
                    gram=zak.product.weight_grams,
                    categorie=GOOGLE_CATEGORIE.get(soort, ""),
                    merk=tenant.name,
                    vanaf=voorbestelbaar_vanaf(product, zak.product),
                )
            )
    return regels


G = "http://base.google.com/ns/1.0"


def _begin_van(dag: date | None) -> str:
    """ "2026-12-01T00:00+01:00": het begin van de dag in de tijdzone van de site (ISO 8601)."""
    if dag is None:
        return ""
    return timezone.make_aware(datetime.combine(dag, time.min)).isoformat(timespec="minutes")


def feed_xml(tenant: Tenant) -> bytes:
    """RSS 2.0 met de ``g:``-velden van Merchant Center."""
    ET.register_namespace("g", G)
    rss = ET.Element("rss", {"version": "2.0"})
    kanaal = ET.SubElement(rss, "channel")
    ET.SubElement(kanaal, "title").text = tenant.name
    ET.SubElement(kanaal, "link").text = f"{canonieke_basis_voor_tenant(tenant)}/winkel/"
    ET.SubElement(kanaal, "description").text = f"Producten van {tenant.name}"
    for regel in feedregels(tenant):
        item = ET.SubElement(kanaal, "item")
        velden = [
            ("id", regel.id),
            ("item_group_id", regel.groep),
            ("title", regel.titel),
            ("description", regel.beschrijving),
            ("link", regel.link),
            ("image_link", regel.foto),
            ("availability", "preorder" if regel.vanaf else "in_stock"),
            ("availability_date", _begin_van(regel.vanaf)),
            ("condition", "new"),
            ("price", f"{regel.prijs:.2f} EUR"),
            ("brand", regel.merk),
            ("identifier_exists", "no"),
            ("google_product_category", regel.categorie),
        ]
        if regel.gram:
            velden += [
                ("unit_pricing_measure", f"{regel.gram}g"),
                ("unit_pricing_base_measure", "1kg"),
                ("shipping_weight", f"{regel.gram} g"),
            ]
        for naam, waarde in velden:
            if waarde:
                ET.SubElement(item, f"{{{G}}}{naam}").text = waarde
        verzending = ET.SubElement(item, f"{{{G}}}shipping")
        ET.SubElement(verzending, f"{{{G}}}country").text = LAND
        ET.SubElement(verzending, f"{{{G}}}price").text = f"{regel.verzending:.2f} EUR"
    xml: bytes = ET.tostring(rss, encoding="utf-8", xml_declaration=True)
    return xml
