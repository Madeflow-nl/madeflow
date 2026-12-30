"""Import logic voor copy_tenant_content management command.

Zie `docs/features/copy-tenant-content.md` voor de werkwijze en scope.
Dit bestand bevat de write-functies die een JSON snapshot inladen in een
doel-tenant met remapped FKs. Skip-on-conflict voor bestaande records,
overwrite voor 1:1 modellen (BakerySettings, BrandKit).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from branding.models import BrandKit, ShowcaseCard
from core.management.commands._copy_tenant_import_images import (
    BAKERY_SETTINGS_IMAGE_FIELDS,
    BRAND_KIT_IMAGE_FIELDS,
    SHOWCASE_IMAGE_FIELDS,
    split_image_fields,
)
from core.management.commands._copy_tenant_import_products import (
    import_keuzelijsten,
    import_product_options,
    import_product_prices,
    import_products,
)
from core.management.commands.copy_tenant_content import (
    TENANT_SAFE_FIELDS,
    ImportReport,
    _set_simple_fields,
)
from core.models import Tenant
from products.models import PriceCategory, ProductCategory, VatCategory
from recipes.models import (
    Ingredient,
    PreparationStep,
    Recipe,
    RecipeCategory,
    RecipeComposition,
    RecipeIngredient,
)
from recipes.services.calc.pas_toe.herstel import zet_rijen_als_vorm
from recipes.services.calc.schrijf import (
    GewensteRegel,
    GewenstKoppel,
    schrijf_koppels,
    schrijf_regels,
)
from site_settings.models import BakerySettings

# Type alias voor de per-model pk mapping
PkMap = dict[str, dict[int, int]]


def import_tenant_content(
    data: dict[str, Any], target_tenant: Tenant, dry_run: bool = False
) -> ImportReport:
    """Schrijf de content uit data naar target_tenant met remapped FKs.

    Roept sequentieel alle _import_* functies aan in topologische volgorde.
    Skip-on-conflict: bestaande records worden overgeslagen. 1:1 modellen
    worden overschreven. Wanneer dry_run=True, rolt de caller (command of
    test) de transaction terug.
    """
    report = ImportReport()
    pk_map: PkMap = {}
    source_pk = int(data.get("source_tenant_pk") or 0)

    _update_tenant_settings(target_tenant, data["tenant_settings"])

    _import_simple(VatCategory, data["vat_categories"], target_tenant, "slug", pk_map, report)
    _import_simple(
        ProductCategory,
        data["product_categories"],
        target_tenant,
        "slug",
        pk_map,
        report,
    )
    _import_simple(
        RecipeCategory,
        data["recipe_categories"],
        target_tenant,
        "name",
        pk_map,
        report,
    )
    _import_simple(Ingredient, data["ingredients"], target_tenant, "name", pk_map, report)

    _import_price_categories(data["price_categories"], target_tenant, pk_map, report)
    nieuw = _import_recipes(data["recipes"], target_tenant, pk_map, report)
    rijen = _Rijen()
    _import_recipe_ingredients(data["recipe_ingredients"], pk_map, report, rijen)
    _import_recipe_compositions(data["recipe_compositions"], pk_map, report, rijen)
    _schrijf_recepten(data["recipes"], pk_map, nieuw, rijen)
    _import_preparation_steps(data["preparation_steps"], pk_map, report)

    import_products(data["products"], target_tenant, source_pk, pk_map, report)
    import_product_prices(data["product_prices"], pk_map, report)
    import_keuzelijsten(
        data.get("keuzelijsten", []),
        data.get("product_keuzelijsten", []),
        target_tenant,
        pk_map,
        report,
    )
    import_product_options(data["product_options"], pk_map, report)

    _import_showcase_cards(data["showcase_cards"], target_tenant, source_pk, report)
    _import_brand_kit(data.get("brand_kit"), target_tenant, source_pk, report)
    _import_bakery_settings(data.get("bakery_settings"), target_tenant, source_pk, report)

    return report


def _update_tenant_settings(target: Tenant, settings: dict[str, Any]) -> None:
    """Update de safe fields op target tenant vanuit de snapshot."""
    changed: list[str] = []
    for name in TENANT_SAFE_FIELDS:
        if name not in settings:
            continue
        if hasattr(target, name):
            setattr(target, name, settings[name])
            changed.append(name)
    if changed:
        target.save(update_fields=changed)


def _import_simple(
    model_cls: Any,
    records: list[dict[str, Any]],
    target: Tenant,
    match_field: str,
    pk_map: PkMap,
    report: ImportReport,
) -> None:
    """Generieke importer voor modellen met alleen tenant FK.

    ``model_cls`` is een Django model class. Match-field is een uniek veld
    binnen tenant (bijv. 'slug' of 'name'). Conflict = skip. Pk-mapping van
    source naar target wordt in pk_map bijgehouden onder de class name.
    """
    existing: dict[Any, int] = {
        getattr(obj, match_field): obj.pk for obj in model_cls.objects.filter(tenant=target)
    }
    model_name = model_cls.__name__
    m: dict[int, int] = {}
    for rec in records:
        source_pk = rec["source_pk"]
        key = rec.get(match_field)
        if key in existing:
            m[source_pk] = existing[key]
            report.add_skipped(model_name)
            continue
        obj = model_cls(tenant=target)
        _set_simple_fields(obj, rec)
        obj.save()
        m[source_pk] = obj.pk
        report.add_imported(model_name)
    pk_map[model_name] = m


def _import_price_categories(
    records: list[dict[str, Any]],
    target: Tenant,
    pk_map: PkMap,
    report: ImportReport,
) -> None:
    """PriceCategory self-ref: non-derived eerst, dan derived met FK remap.

    Het model heeft een CHECK constraint pricecategory_derived_pair die
    `source_category` en `discount_percentage` als paar verplicht. Daarom
    niet tijdelijk source_category=None zetten (dat breekt de check).
    In plaats daarvan: splits records op derived vs non-derived en importeer
    in twee passes met correcte FK direct.
    """
    existing = {obj.slug: obj.pk for obj in PriceCategory.objects.filter(tenant=target)}
    m: dict[int, int] = {}
    non_derived = [r for r in records if r.get("source_category_source_pk") is None]
    derived = [r for r in records if r.get("source_category_source_pk") is not None]

    def _create_one(rec: dict[str, Any]) -> None:
        source_pk = rec["source_pk"]
        slug = rec.get("slug")
        if slug in existing:
            m[source_pk] = existing[slug]
            report.add_skipped("PriceCategory")
            return
        obj = PriceCategory(tenant=target)
        _set_simple_fields(obj, rec)
        source_cat_source_pk = rec.get("source_category_source_pk")
        if source_cat_source_pk is not None:
            obj.source_category_id = m.get(source_cat_source_pk)
            if obj.source_category_id is None:
                report.add_warning(
                    f"PriceCategory source_pk={source_pk} verwijst naar "
                    f"onbekende source_category source_pk={source_cat_source_pk}, "
                    "wordt overgeslagen"
                )
                report.add_skipped("PriceCategory")
                return
        obj.save()
        m[source_pk] = obj.pk
        report.add_imported("PriceCategory")

    for rec in non_derived:
        _create_one(rec)
    for rec in derived:
        _create_one(rec)
    pk_map["PriceCategory"] = m


def _import_recipes(
    records: list[dict[str, Any]],
    target: Tenant,
    pk_map: PkMap,
    report: ImportReport,
) -> set[int]:
    """Recepten zonder regels; geeft de pk's van de nieuwe (een bestaande naam wordt
    overgeslagen en krijgt alleen ontbrekende regels erbij, zoals voorheen)."""
    existing = {obj.name: obj.pk for obj in Recipe.objects.filter(tenant=target)}
    category_map = pk_map.get("RecipeCategory", {})
    m: dict[int, int] = {}
    nieuw: set[int] = set()
    for rec in records:
        source_pk = rec["source_pk"]
        name = rec.get("name")
        if name in existing:
            m[source_pk] = existing[name]
            report.add_skipped("Recipe")
            continue
        obj = Recipe(tenant=target)
        _set_simple_fields(obj, rec)
        cat_source_pk = rec.get("category_source_pk")
        obj.category_id = category_map.get(cat_source_pk) if cat_source_pk else None
        obj.save()
        m[source_pk] = obj.pk
        nieuw.add(obj.pk)
        report.add_imported("Recipe")
    pk_map["Recipe"] = m
    return nieuw


@dataclass
class _Rijen:
    """Regels en koppels per doelrecept, zoals de bron ze heeft; geschreven via de vorm."""

    regels: dict[int, list[GewensteRegel]] = field(default_factory=dict)
    koppels: dict[int, list[GewenstKoppel]] = field(default_factory=dict)
    koppel_rekenwijzen: dict[int, dict[int, str]] = field(default_factory=dict)


def _dec(waarde: Any) -> Decimal | None:
    return Decimal(str(waarde)) if waarde not in (None, "") else None


def _import_recipe_ingredients(
    records: list[dict[str, Any]],
    pk_map: PkMap,
    report: ImportReport,
    rijen: _Rijen,
) -> None:
    recipe_map = pk_map.get("Recipe", {})
    ingredient_map = pk_map.get("Ingredient", {})
    for rec in records:
        recipe_pk = recipe_map.get(rec["recipe_source_pk"])
        ingredient_pk = ingredient_map.get(rec["ingredient_source_pk"])
        if not recipe_pk or not ingredient_pk:
            report.add_warning(
                f"RecipeIngredient source_pk={rec['source_pk']} verwijst naar "
                "onbekende recipe/ingredient, overgeslagen"
            )
            report.add_skipped("RecipeIngredient")
            continue
        # Idempotent: als deze ingredient al aan dit recept zit, skip
        al = rijen.regels.setdefault(recipe_pk, [])
        if (
            any(r.ingredient_id == ingredient_pk for r in al)
            or RecipeIngredient.objects.filter(
                recipe_id=recipe_pk, ingredient_id=ingredient_pk
            ).exists()
        ):
            report.add_skipped("RecipeIngredient")
            continue
        al.append(
            GewensteRegel(
                ingredient_id=ingredient_pk,
                percentage=_dec(rec.get("percentage")),
                amount_grams=_dec(rec.get("amount_grams")),
                input_mode=rec.get("input_mode") or "gram",
                is_flour=bool(rec.get("is_flour")),
                is_weekwater=bool(rec.get("is_weekwater")),
                display_order=rec.get("display_order") or 0,
            )
        )
        report.add_imported("RecipeIngredient")


def _import_recipe_compositions(
    records: list[dict[str, Any]],
    pk_map: PkMap,
    report: ImportReport,
    rijen: _Rijen,
) -> None:
    recipe_map = pk_map.get("Recipe", {})
    for rec in records:
        parent_pk = recipe_map.get(rec["parent_recipe_source_pk"])
        child_pk = recipe_map.get(rec["child_recipe_source_pk"])
        if not parent_pk or not child_pk:
            report.add_warning(
                f"RecipeComposition source_pk={rec['source_pk']} verwijst "
                "naar onbekende parent/child recipe, overgeslagen"
            )
            report.add_skipped("RecipeComposition")
            continue
        # Idempotent: unique_together op (parent, child), skip als al bestaat
        al = rijen.koppels.setdefault(parent_pk, [])
        if (
            any(k.child_recipe_id == child_pk for k in al)
            or RecipeComposition.objects.filter(
                parent_recipe_id=parent_pk, child_recipe_id=child_pk
            ).exists()
        ):
            report.add_skipped("RecipeComposition")
            continue
        al.append(
            GewenstKoppel(
                child_recipe_id=child_pk,
                role=rec["role"],
                is_main_dough_ingredient=bool(rec.get("is_main_dough_ingredient")),
                amount_grams=_dec(rec.get("amount_grams")),
                percentage=_dec(rec.get("percentage")),
                display_order=rec.get("display_order") or 0,
            )
        )
        if rec.get("rekenwijze"):
            rijen.koppel_rekenwijzen.setdefault(parent_pk, {})[child_pk] = rec["rekenwijze"]
        report.add_imported("RecipeComposition")


def _schrijf_recepten(
    records: list[dict[str, Any]], pk_map: PkMap, nieuw: set[int], rijen: _Rijen
) -> None:
    """Een nieuw recept krijgt zijn regels en koppels via de vorm (R11c: per regel één getal,
    de rekenwijze en batch van de bron), subrecepten eerst. Een bestaand recept met dezelfde
    naam krijgt alleen de ontbrekende rijen erbij, letterlijk (gedrag van vóór R11c)."""
    rekenwijze = {
        pk_map["Recipe"][r["source_pk"]]: r.get("rekenwijze") or ""
        for r in records
        if r["source_pk"] in pk_map.get("Recipe", {})
    }
    klaar: set[int] = set()

    def schrijf(pk: int) -> None:
        if pk in klaar:
            return
        klaar.add(pk)
        for koppel in rijen.koppels.get(pk, []):
            if koppel.child_recipe_id in nieuw:
                schrijf(koppel.child_recipe_id)
        recipe = Recipe.objects.get(pk=pk)
        if pk in nieuw:
            zet_rijen_als_vorm(
                recipe,
                rijen.regels.get(pk, []),
                rijen.koppels.get(pk, []),
                rekenwijze=rekenwijze.get(pk, ""),
                koppel_rekenwijzen=rijen.koppel_rekenwijzen.get(pk, {}),
            )
        elif rijen.regels.get(pk) or rijen.koppels.get(pk):
            _voeg_toe(recipe, rijen, pk)

    for pk in sorted(nieuw | set(rijen.regels) | set(rijen.koppels)):
        schrijf(pk)


def _voeg_toe(recipe: Recipe, rijen: _Rijen, pk: int) -> None:
    """Ontbrekende rijen bij een bestaand recept, letterlijk; de bestaande blijven gelijk."""
    bestaand = [
        GewensteRegel(
            ingredient_id=r.ingredient_id,
            percentage=r.percentage,
            amount_grams=r.amount_grams,
            input_mode=r.input_mode,
            is_flour=r.is_flour,
            is_weekwater=r.is_weekwater,
            display_order=r.display_order,
        )
        for r in recipe.recipe_ingredients.order_by("display_order", "pk")
    ]
    koppels = [
        GewenstKoppel(
            child_recipe_id=k.child_recipe_id,
            role=k.role,
            is_main_dough_ingredient=k.is_main_dough_ingredient,
            amount_grams=k.amount_grams,
            percentage=k.percentage,
            display_order=k.display_order,
        )
        for k in RecipeComposition.objects.filter(parent_recipe=recipe)
    ]
    schrijf_koppels(recipe, koppels + rijen.koppels.get(pk, []))
    for kind_id, wijze in rijen.koppel_rekenwijzen.get(pk, {}).items():
        RecipeComposition.objects.filter(parent_recipe=recipe, child_recipe_id=kind_id).update(
            rekenwijze=wijze
        )
    schrijf_regels(recipe, bestaand + rijen.regels.get(pk, []))


def _import_preparation_steps(
    records: list[dict[str, Any]],
    pk_map: PkMap,
    report: ImportReport,
) -> None:
    recipe_map = pk_map.get("Recipe", {})
    # Idempotent: als een target recipe al steps heeft, neem we aan dat
    # die al geimporteerd zijn en skippen we alle nieuwe.
    recipes_with_steps = set(
        PreparationStep.objects.filter(recipe_id__in=recipe_map.values()).values_list(
            "recipe_id", flat=True
        )
    )
    for rec in records:
        recipe_pk = recipe_map.get(rec["recipe_source_pk"])
        if not recipe_pk:
            report.add_warning(
                f"PreparationStep source_pk={rec['source_pk']} verwijst "
                "naar onbekend recipe, overgeslagen"
            )
            report.add_skipped("PreparationStep")
            continue
        if recipe_pk in recipes_with_steps:
            report.add_skipped("PreparationStep")
            continue
        obj = PreparationStep(recipe_id=recipe_pk)
        _set_simple_fields(obj, rec)
        obj.save()
        report.add_imported("PreparationStep")


def _import_showcase_cards(
    records: list[dict[str, Any]],
    target: Tenant,
    source_pk: int,
    report: ImportReport,
) -> None:
    """Import ShowcaseCard records via bulk_create (save-bypass).

    ShowcaseCard.image is REQUIRED (geen null/blank) dus we kunnen de
    image niet clearen en later via .update() zetten. In plaats daarvan:
    zet het rewritten pad direct op het instance (string assignment
    creeert een FieldFile zonder de file te openen), dan bulk_create
    voor raw SQL INSERT zonder save() / full_clean() / image-processing.
    """
    if not records:
        return
    objs: list[ShowcaseCard] = []
    for rec in records:
        clean_rec, image_paths = split_image_fields(
            rec, SHOWCASE_IMAGE_FIELDS, source_pk, target.pk
        )
        obj = ShowcaseCard(tenant=target)
        _set_simple_fields(obj, clean_rec)
        if "image" in image_paths:
            # String assignment zet FieldFile.name zonder file te openen.
            obj.image = image_paths["image"]
        objs.append(obj)
    ShowcaseCard.objects.bulk_create(objs)
    for _ in objs:
        report.add_imported("ShowcaseCard")


def _import_brand_kit(
    rec: dict[str, Any] | None,
    target: Tenant,
    source_pk: int,
    report: ImportReport,
) -> None:
    """BrandKit is 1:1, altijd overwrite op target.

    Image fields worden apart via .filter().update() geschreven na de
    save() zodat BrandKit.save() niet probeert om non-existent files te
    openen voor logo/favicon/hero processing.
    """
    if rec is None:
        return
    clean_rec, image_paths = split_image_fields(rec, BRAND_KIT_IMAGE_FIELDS, source_pk, target.pk)
    obj, _created = BrandKit.objects.get_or_create(tenant=target)
    # Clear image fields op bestaande instance zodat save() geen oude
    # paden als "unchanged" ziet en geen proces-path triggert. Alle
    # BrandKit image fields zijn blank=True, null=True dus clearen is
    # veilig voor full_clean().
    for field_name in BRAND_KIT_IMAGE_FIELDS:
        setattr(obj, field_name, None)
    _set_simple_fields(obj, clean_rec)
    obj.save()
    if image_paths:
        BrandKit.objects.filter(pk=obj.pk).update(**image_paths)
    report.add_imported("BrandKit")


def _import_bakery_settings(
    rec: dict[str, Any] | None,
    target: Tenant,
    source_pk: int,
    report: ImportReport,
) -> None:
    """BakerySettings is 1:1, altijd overwrite op target.

    BakerySettings heeft geen custom save() override, maar we gebruiken
    hetzelfde save-then-update pattern voor consistentie met BrandKit
    en bescherming tegen toekomstige save() overrides die image-files
    fysiek zouden willen openen.
    """
    if rec is None:
        return
    clean_rec, image_paths = split_image_fields(
        rec, BAKERY_SETTINGS_IMAGE_FIELDS, source_pk, target.pk
    )
    obj, _created = BakerySettings.objects.get_or_create(
        tenant=target, defaults={"bakery_name": target.name or "Bakkerij"}
    )
    for field_name in BAKERY_SETTINGS_IMAGE_FIELDS:
        setattr(obj, field_name, None)
    _set_simple_fields(obj, clean_rec)
    obj.save()
    if image_paths:
        BakerySettings.objects.filter(pk=obj.pk).update(**image_paths)
    report.add_imported("BakerySettings")
