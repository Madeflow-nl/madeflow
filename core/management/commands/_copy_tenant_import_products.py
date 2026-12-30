"""Product-specifieke import functies voor copy_tenant_content.

Gesplitst uit `_copy_tenant_import.py` zodat beide bestanden onder het
400-regel budget blijven (ADR-0001). Bevat Product (met parent/variant
ordering en image path rewrite), ProductPrice, en ProductOption.
"""

from __future__ import annotations

from typing import Any

from core.management.commands.copy_tenant_content import (
    ImportReport,
    _rewrite_image_path,
    _set_simple_fields,
)
from core.models import Tenant
from products.models import Keuzelijst, Product, ProductKeuzelijst, ProductOption, ProductPrice

PkMap = dict[str, dict[int, int]]


def import_products(
    records: list[dict[str, Any]],
    target: Tenant,
    source_pk: int,
    pk_map: PkMap,
    report: ImportReport,
) -> None:
    """Import products in two passes: parents eerst, dan variants.

    FKs worden remapped via pk_map voor VatCategory, Recipe, ProductCategory.
    Image paden worden herschreven van tenants/{source_pk}/ naar
    tenants/{target.pk}/. Bestaande producten (gematcht op SKU) worden
    overgeslagen.
    """
    existing_by_sku: dict[str, int] = {}
    for obj in Product.objects.filter(tenant=target):
        if obj.sku:
            existing_by_sku[obj.sku] = obj.pk

    vat_map = pk_map.get("VatCategory", {})
    recipe_map = pk_map.get("Recipe", {})
    category_map = pk_map.get("ProductCategory", {})

    parents = [r for r in records if r.get("parent_source_pk") is None]
    variants = [r for r in records if r.get("parent_source_pk") is not None]
    m: dict[int, int] = {}

    def _create_one(rec: dict[str, Any]) -> None:
        source_product_pk = rec["source_pk"]
        sku = rec.get("sku") or ""
        if sku and sku in existing_by_sku:
            m[source_product_pk] = existing_by_sku[sku]
            report.add_skipped("Product")
            return

        obj = Product(tenant=target)
        _set_simple_fields(obj, rec)

        if obj.image:
            obj.image.name = _rewrite_image_path(obj.image.name, source_pk, target.pk)
        if obj.image_secondary:
            obj.image_secondary.name = _rewrite_image_path(
                obj.image_secondary.name, source_pk, target.pk
            )

        vat_source = rec.get("vat_category_source_pk")
        obj.vat_category_id = vat_map.get(vat_source) if vat_source else None

        recipe_source = rec.get("recipe_source_pk")
        if recipe_source:
            remapped = recipe_map.get(recipe_source)
            if remapped is None:
                report.add_warning(
                    f"Product source_pk={source_product_pk} verwijst naar "
                    f"onbekend recipe source_pk={recipe_source}, recipe=NULL"
                )
            obj.recipe_id = remapped
        else:
            obj.recipe_id = None

        parent_source = rec.get("parent_source_pk")
        obj.parent_id = m.get(parent_source) if parent_source else None

        obj.save()
        m[source_product_pk] = obj.pk

        cat_source_pks = rec.get("category_source_pks", []) or []
        target_cat_pks = [category_map[c] for c in cat_source_pks if c in category_map]
        if target_cat_pks:
            obj.categories.set(target_cat_pks)

        if sku:
            existing_by_sku[sku] = obj.pk
        report.add_imported("Product")

    for rec in parents:
        _create_one(rec)
    for rec in variants:
        _create_one(rec)

    pk_map["Product"] = m


def import_product_prices(
    records: list[dict[str, Any]],
    pk_map: PkMap,
    report: ImportReport,
) -> None:
    product_map = pk_map.get("Product", {})
    price_cat_map = pk_map.get("PriceCategory", {})
    for rec in records:
        product_pk = product_map.get(rec["product_source_pk"])
        cat_pk = price_cat_map.get(rec["category_source_pk"])
        if not product_pk or not cat_pk:
            report.add_skipped("ProductPrice")
            continue
        if ProductPrice.objects.filter(product_id=product_pk, category_id=cat_pk).exists():
            report.add_skipped("ProductPrice")
            continue
        obj = ProductPrice(product_id=product_pk, category_id=cat_pk)
        _set_simple_fields(obj, rec)
        obj.save()
        report.add_imported("ProductPrice")


def import_keuzelijsten(
    lijsten: list[dict[str, Any]],
    koppelingen: list[dict[str, Any]],
    target: Tenant,
    pk_map: PkMap,
    report: ImportReport,
) -> None:
    """Keuzelijsten en hun koppelingen (ADR-0025); een lijst met dezelfde naam wordt hergebruikt.

    Oude exports zonder keuzelijsten geven lege lijsten: dan maken de opties zelf hun lijst
    "Opties" via ``ProductOption.save``.
    """
    bestaand = {lijst.naam: lijst.pk for lijst in Keuzelijst.objects.for_tenant(target)}
    lijst_map: dict[int, int] = {}
    for rec in lijsten:
        if rec["naam"] in bestaand:
            lijst_map[rec["source_pk"]] = bestaand[rec["naam"]]
            report.add_skipped("Keuzelijst")
            continue
        lijst = Keuzelijst(tenant=target)
        _set_simple_fields(lijst, rec)
        lijst.save()
        lijst_map[rec["source_pk"]] = bestaand[lijst.naam] = lijst.pk
        report.add_imported("Keuzelijst")
    pk_map["Keuzelijst"] = lijst_map

    product_map = pk_map.get("Product", {})
    for rec in koppelingen:
        product_pk = product_map.get(rec["product_source_pk"])
        lijst_pk = lijst_map.get(rec["lijst_source_pk"])
        if (
            not product_pk
            or not lijst_pk
            or ProductKeuzelijst.objects.filter(
                tenant=target, product_id=product_pk, lijst_id=lijst_pk
            ).exists()
        ):
            report.add_skipped("ProductKeuzelijst")
            continue
        koppeling = ProductKeuzelijst(tenant=target, product_id=product_pk, lijst_id=lijst_pk)
        _set_simple_fields(koppeling, rec)
        koppeling.save()
        report.add_imported("ProductKeuzelijst")


def import_product_options(
    records: list[dict[str, Any]],
    pk_map: PkMap,
    report: ImportReport,
) -> None:
    """Keuzes in hun (geïmporteerde) lijst; een keuze die daar al met die naam staat, slaat over."""
    product_map = pk_map.get("Product", {})
    lijst_map = pk_map.get("Keuzelijst", {})
    for rec in records:
        bron_product = rec.get("product_source_pk")
        product_pk = product_map.get(bron_product) if bron_product else None
        lijst_pk = lijst_map.get(rec.get("lijst_source_pk") or 0)
        if (bron_product and not product_pk) or (not product_pk and not lijst_pk):
            report.add_skipped("ProductOption")
            continue
        if lijst_pk and ProductOption.objects.filter(lijst_id=lijst_pk, name=rec["name"]).exists():
            report.add_skipped("ProductOption")
            continue
        obj = ProductOption(product_id=product_pk)
        if lijst_pk:
            obj.lijst_id = lijst_pk
        _set_simple_fields(obj, rec)
        obj.save()
        report.add_imported("ProductOption")
