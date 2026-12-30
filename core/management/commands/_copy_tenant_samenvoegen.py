"""Samenvoegen: een winkel opnemen in een bestaande, levende webshop.

Plan: (intern plan) Anders dan de gewone import (die een
testtenant vult en BrandKit, BakerySettings en tenantvelden 1-op-1 overschrijft) laat
samenvoegen alles van het doel ongemoeid en voegt alleen catalogus toe:

- Categorieën op slug, producten op naam (hoofdproduct) of SKU: bestaat het al bij het doel,
  dan wint het doel (besluit 31 okt 2026) en wijst de kaart naar het bestaande product.
- Verzendregels (``is_shipping_fee``) gaan alleen mee als het doel die verzendsoort nog niet
  heeft: het doel kent "bezorgen", de post-soorten (pakket, brievenbuspakje, retourlabel) komen mee.
- Elke prijs van de standaard-prijscategorie van de bron komt op de standaard van het doel.
- Alles wat mee komt staat uit de productie (``exclude_from_production``, besluit 31 okt).
- Uit: een kaart oud pad naar nieuw pad voor ``Tenant.verhuis_kaart`` van de bron.
"""

from __future__ import annotations

from typing import Any

from core.management.commands.copy_tenant_content import (
    ImportReport,
    _rewrite_image_path,
    _set_simple_fields,
)
from core.models import Tenant
from products.models import PriceCategory, Product, ProductCategory, ProductPrice, VatCategory


def samenvoegen(data: dict[str, Any], doel: Tenant) -> tuple[ImportReport, dict[str, str]]:
    """Voeg de catalogus uit ``data`` toe aan ``doel``. Geeft het rapport en de verhuiskaart."""
    report = ImportReport()
    bron_pk = int(data.get("source_tenant_pk") or 0)

    vat_map = _vat(data["vat_categories"], doel, report)
    cat_map, slug_map = _categorieen(data["product_categories"], doel, report)
    prijs_map = _prijscategorieen(data["price_categories"], doel, report)
    product_map, nieuw = _producten(data["products"], doel, bron_pk, vat_map, cat_map, report)
    _prijzen(data["product_prices"], product_map, nieuw, prijs_map, report)

    kaart: dict[str, str] = {}
    for oud_pk, nieuw_pk in product_map.items():
        kaart[f"/product/{oud_pk}/"] = f"/product/{nieuw_pk}/"
    for oud_slug, nieuw_slug in slug_map.items():
        kaart[f"categorie:{oud_slug}"] = f"/assortiment/?categorie={nieuw_slug}"
    return report, kaart


def _vat(records: list[dict[str, Any]], doel: Tenant, report: ImportReport) -> dict[int, int]:
    """Btw-categorie op tarief: het doel heeft dezelfde tarieven, alleen andere namen."""
    bestaand = {str(v.rate): v.pk for v in VatCategory.objects.filter(tenant=doel)}
    m: dict[int, int] = {}
    for rec in records:
        pk = bestaand.get(str(rec.get("rate")))
        if pk is None:
            report.add_warning(f"Btw-tarief {rec.get('rate')} ontbreekt bij het doel")
            continue
        m[rec["source_pk"]] = pk
        report.add_skipped("VatCategory")
    return m


def _categorieen(
    records: list[dict[str, Any]], doel: Tenant, report: ImportReport
) -> tuple[dict[int, int], dict[str, str]]:
    bestaand = {c.slug: c for c in ProductCategory.objects.filter(tenant=doel)}
    m: dict[int, int] = {}
    slugs: dict[str, str] = {}
    for rec in records:
        slug = rec.get("slug") or ""
        cat = bestaand.get(slug)
        if cat is None:
            cat = ProductCategory(tenant=doel)
            _set_simple_fields(cat, rec)
            cat.save()
            bestaand[cat.slug] = cat
            report.add_imported("ProductCategory")
        else:
            report.add_skipped("ProductCategory")
        m[rec["source_pk"]] = cat.pk
        slugs[slug] = cat.slug
    return m, slugs


def _prijscategorieen(
    records: list[dict[str, Any]], doel: Tenant, report: ImportReport
) -> dict[int, int]:
    """Alleen de standaard van de bron telt (een winkel voor particulieren); die wordt de standaard van het doel."""
    standaard = PriceCategory.objects.filter(tenant=doel, is_default=True).first()
    m: dict[int, int] = {}
    for rec in records:
        if rec.get("is_default") and standaard is not None:
            m[rec["source_pk"]] = standaard.pk
        else:
            report.add_warning(f"Prijscategorie {rec.get('slug')} van de bron niet meegenomen")
    return m


class _Doel:
    """Wat het doel al heeft, om dubbelen te herkennen."""

    def __init__(self, doel: Tenant) -> None:
        self.hoofd_op_naam = {
            p.name.strip().lower(): p.pk
            for p in Product.objects.filter(tenant=doel, parent__isnull=True, is_archived=False)
        }
        # SKU telt alleen samen met de naam: automatische codes (SKU-0001 ...) bestaan in elke
        # winkel en horen daar bij andere producten (31 okt: 23 botsingen tussen de twee winkels).
        self.op_sku = {
            p.sku: (p.pk, p.name.strip().lower())
            for p in Product.objects.filter(tenant=doel).exclude(sku="")
        }
        self.verzendsoorten = set(
            Product.objects.filter(tenant=doel, is_shipping_fee=True).values_list(
                "shipping_kind", flat=True
            )
        )

    def bestaand(self, rec: dict[str, Any]) -> int | None:
        """Het product van het doel dat hetzelfde is, of None."""
        naam = (rec.get("name") or "").strip().lower()
        treffer = self.op_sku.get(rec.get("sku") or "")
        if treffer and treffer[1] == naam:
            return treffer[0]
        if rec.get("parent_source_pk") is None:
            return self.hoofd_op_naam.get(naam)
        return None


def _producten(
    records: list[dict[str, Any]],
    doel: Tenant,
    bron_pk: int,
    vat_map: dict[int, int],
    cat_map: dict[int, int],
    report: ImportReport,
) -> tuple[dict[int, int], set[int]]:
    kennis = _Doel(doel)
    m: dict[int, int] = {}
    nieuw: set[int] = set()
    overgeslagen_hoofd: set[int] = set()
    ouders = [r for r in records if r.get("parent_source_pk") is None]
    varianten = [r for r in records if r.get("parent_source_pk") is not None]
    for rec in ouders + varianten:
        bron = rec["source_pk"]
        ouder_bron = rec.get("parent_source_pk")
        if rec.get("is_shipping_fee") and rec.get("shipping_kind") in kennis.verzendsoorten:
            # Het doel heeft deze verzendsoort al (bv. "bezorgen"); post-soorten komen wel mee.
            report.add_skipped("Product")
            continue
        if ouder_bron in overgeslagen_hoofd:
            # Variant van een product dat het doel al heeft: de kaart wijst naar dat product.
            m[bron] = m[ouder_bron]
            report.add_skipped("Product")
            continue
        bestaand = kennis.bestaand(rec)
        if bestaand is not None:
            m[bron] = bestaand
            if ouder_bron is None:
                overgeslagen_hoofd.add(bron)
            report.add_skipped("Product")
            continue
        obj = _maak_product(rec, doel, bron_pk, vat_map, m.get(ouder_bron or 0), kennis)
        cats = [cat_map[c] for c in rec.get("category_source_pks", []) or [] if c in cat_map]
        if cats:
            obj.categories.set(cats)
        m[bron] = obj.pk
        nieuw.add(obj.pk)
        report.add_imported("Product")
    return m, nieuw


def _maak_product(
    rec: dict[str, Any],
    doel: Tenant,
    bron_pk: int,
    vat_map: dict[int, int],
    ouder_pk: int | None,
    kennis: _Doel,
) -> Product:
    obj = Product(tenant=doel)
    _set_simple_fields(obj, rec)
    sku = rec.get("sku") or ""
    if sku in kennis.op_sku or sku.startswith("SKU-"):
        obj.sku = ""  # bezet of automatisch: het doel geeft een eigen code
    for veld in ("image", "image_secondary", "download_bestand"):
        bestand = getattr(obj, veld, None)
        if bestand:
            bestand.name = _rewrite_image_path(bestand.name, bron_pk, doel.pk)
    vat = rec.get("vat_category_source_pk")
    obj.vat_category_id = vat_map.get(vat) if vat else None
    obj.recipe_id = None
    obj.parent_id = ouder_pk
    obj.exclude_from_production = True
    obj.save()
    if obj.sku:
        kennis.op_sku[obj.sku] = (obj.pk, (rec.get("name") or "").strip().lower())
    return obj


def _prijzen(
    records: list[dict[str, Any]],
    product_map: dict[int, int],
    nieuw: set[int],
    prijs_map: dict[int, int],
    report: ImportReport,
) -> None:
    """Alleen prijzen van nieuw aangemaakte producten; een bestaand product houdt zijn prijs."""
    for rec in records:
        product = product_map.get(rec["product_source_pk"])
        cat = prijs_map.get(rec["category_source_pk"])
        if not product or not cat or product not in nieuw:
            report.add_skipped("ProductPrice")
            continue
        if ProductPrice.objects.filter(product_id=product, category_id=cat).exists():
            report.add_skipped("ProductPrice")
            continue
        obj = ProductPrice(product_id=product, category_id=cat)
        _set_simple_fields(obj, rec)
        obj.save()
        report.add_imported("ProductPrice")
