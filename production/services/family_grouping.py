"""Family grouping: groepeert producten per basisdeeg, hergebruikt bestaande
PreparationContext-sectie-data; geen nieuwe recipe-calculaties of DB-queries.
Secties zonder data voor een familie vallen weg; wrapper-refs worden gemerged.
"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import TYPE_CHECKING

from core.models import Tenant
from production.dataclasses import (
    ChildReference,
    FamilyProduct,
    FamilySection,
    FamilySectionIngredient,
    PreparationContext,
    PreparationProduct,
    PreparationSection,
    ProductFamily,
)
from products.models import Product
from recipes.constants import ComponentRole
from recipes.models import Recipe, RecipeComposition

if TYPE_CHECKING:
    from recipes.services.recipe_calc import ComponentResult


def _short_name(name: str) -> str:
    """Compacte kolom-naam voor proceskaart headers (eerste 2 woorden, max 16 tekens)."""
    words = name.split()
    short = " ".join(words[:2])
    return short[:16]


def _role_from_components(components: list[ComponentResult | None]) -> str:
    """Bepaal de sectie-rol uit het eerste niet-None component.

    Basisdeeg en onbekende rollen krijgen 'hoofddeeg' (goud-styling op de kaart).
    """
    sample = next((c for c in components if c is not None), None)
    if sample is None:
        return "hoofddeeg"
    if sample.role == "afwerking":
        return "afwerking"
    if sample.role == "voorbereiding":
        return "voorbereiding"
    return "hoofddeeg"


def _collect_basisdeeg_map(
    product_ids: list[int],
    tenant: Tenant,
) -> tuple[dict[int, int], dict[int, tuple[int, str]], dict[int, str]]:
    """Bouw product→recipe, wrapper→basisdeeg en basisdeeg-target mappings.

    Retourneert drie mappings:
    - product_recipe: {product_id: recipe_id}
    - basisdeeg_links: {parent_recipe_id: (basis_recipe_id, basis_recipe_name)} —
      recepten die een basisdeeg-compositie hebben (wrappers zoals Cereal→Zondag)
    - basis_targets: {child_recipe_id: child_recipe_name} — recepten die als
      basisdeeg-target worden gebruikt (Zondag zelf), zodat producten die het
      target-recept DIRECT gebruiken ook in die familie belanden.

    Drie queries (1× Product, 1× RecipeComposition voor wrappers, 1× alle
    basisdeeg-targets), allemaal tenant-scoped.
    """
    # Effectief recept: een variant heeft recipe_id=None en deelt het recept van de
    # parent (spiegelt `_effective_recipe` in preparation.py). Zonder de parent-fallback
    # vielen varianten in de loose-tak en kregen ze elk een eigen familie.
    product_recipe: dict[int, int] = {}
    for pid, rid, parent_rid in Product.objects.filter(
        id__in=product_ids, tenant=tenant
    ).values_list("id", "recipe_id", "parent__recipe_id"):
        effective = rid if rid is not None else parent_rid
        if effective is not None:
            product_recipe[pid] = effective

    basisdeeg_links: dict[int, tuple[int, str]] = {}
    recipe_ids = list(set(product_recipe.values()))
    if recipe_ids:
        wrapper_rows = RecipeComposition.objects.filter(
            parent_recipe__tenant=tenant,
            role=ComponentRole.BASISDEEG,
            parent_recipe_id__in=recipe_ids,
        ).values_list("parent_recipe_id", "child_recipe_id", "child_recipe__name")
        for parent_id, child_id, child_name in wrapper_rows:
            basisdeeg_links[parent_id] = (child_id, child_name)

    basis_targets: dict[int, str] = {}
    target_rows = (
        RecipeComposition.objects.filter(
            parent_recipe__tenant=tenant,
            role=ComponentRole.BASISDEEG,
        )
        .values_list("child_recipe_id", "child_recipe__name")
        .distinct()
    )
    for child_id, child_name in target_rows:
        basis_targets[child_id] = child_name

    return product_recipe, basisdeeg_links, basis_targets


def _build_family_product(prep_product: PreparationProduct) -> FamilyProduct:
    return FamilyProduct(
        product_id=prep_product.product_id,
        product_name=prep_product.product_name,
        short_name=_short_name(prep_product.product_name),
        quantity=prep_product.quantity,
        weight_g=prep_product.weight_g,
        dough_weight_g=prep_product.portioneergewicht_g,
        portion_weight_g=prep_product.portion_weight_g,
        batch_count=prep_product.batch_count,
        versie=prep_product.versie,
    )


def _build_family_section(
    section: PreparationSection,
    family_indices: list[int],
) -> FamilySection | None:
    """Bouw FamilySection door globale sectie te filteren op family-indices.

    Retourneert None als geen enkel family-product ingredient- of child_ref-gewicht
    in deze sectie heeft.
    """
    family_components: list[ComponentResult | None] = [
        section.components[i] for i in family_indices
    ]

    ingredient_names: list[str] = []
    seen: set[str] = set()
    for comp in family_components:
        if comp is None:
            continue
        for ing in comp.ingredients:
            if ing.ingredient_name not in seen:
                seen.add(ing.ingredient_name)
                ingredient_names.append(ing.ingredient_name)

    product_ing_maps: list[dict[str, Decimal]] = []
    for comp in family_components:
        ing_map: dict[str, Decimal] = {}
        if comp is not None:
            for ing in comp.ingredients:
                ing_map[ing.ingredient_name] = (
                    ing_map.get(ing.ingredient_name, Decimal("0")) + ing.grams
                )
        product_ing_maps.append(ing_map)

    ingredients: list[FamilySectionIngredient] = []
    for ing_name in ingredient_names:
        weights: list[Decimal | None] = []
        total = Decimal("0")
        for ing_map in product_ing_maps:
            grams = ing_map.get(ing_name)
            weights.append(grams)
            if grams is not None:
                total += grams
        ingredients.append(
            FamilySectionIngredient(
                name=ing_name,
                weights_per_product=weights,
                total=total,
            )
        )

    family_child_refs: list[ChildReference] = []
    for ref in section.child_refs:
        family_weights: list[Decimal | None] = [
            ref.weights[i] if i < len(ref.weights) else None for i in family_indices
        ]
        ref_total = sum((w for w in family_weights if w is not None), Decimal("0"))
        family_child_refs.append(
            ChildReference(
                label=ref.label,
                weights=family_weights,
                total=ref_total,
                role=ref.role,
            )
        )

    has_ingredient = any(w is not None for ing in ingredients for w in ing.weights_per_product)
    has_ref = any(w is not None for ref in family_child_refs for w in ref.weights)
    if not has_ingredient and not has_ref:
        return None

    voorb_refs = [r for r in family_child_refs if r.role != "afwerking"]
    subtotal: list[Decimal] = []
    for idx in range(len(family_indices)):
        per_product = sum(product_ing_maps[idx].values(), Decimal("0"))
        for ref in voorb_refs:
            weight = ref.weights[idx] if idx < len(ref.weights) else None
            if weight is not None:
                per_product += weight
        subtotal.append(per_product)

    return FamilySection(
        label=section.label,
        role=_role_from_components(family_components),
        prep_notes=section.prep_notes,
        ingredients=ingredients,
        child_refs=family_child_refs,
        subtotal_per_product=subtotal,
    )


def _merge_wrapper_sections(
    family_sections: list[FamilySection],
    basis_recipe_name: str,
) -> list[FamilySection]:
    """Merge wrapper-hoofddeeg-secties in de shared basisdeeg-sectie.

    In een familie met basisdeeg bestaat er één "shared" hoofddeeg-sectie
    (het basisdeeg-recept). Andere secties met role='hoofddeeg' horen bij
    wrapper-recepten (bv. Rozijnen of Lebrain): die merge we in de shared
    sectie zodat er één hoofddeeg-blok overblijft met alle ingredient- en
    child_ref-rijen. Producten die een wrapper-extra niet gebruiken tonen
    None in die cel; de baker ziet zo direct welke extras waar horen.

    Losse families (basis_recipe_name=='') hebben geen merge-doel en blijven
    ongewijzigd.
    """
    if not basis_recipe_name:
        return family_sections

    shared_idx = next(
        (
            i
            for i, s in enumerate(family_sections)
            if s.role == "hoofddeeg" and s.label == basis_recipe_name
        ),
        None,
    )
    if shared_idx is None:
        return family_sections

    wrapper_positions = [
        i
        for i, s in enumerate(family_sections)
        if s.role == "hoofddeeg" and s.label != basis_recipe_name
    ]
    if not wrapper_positions:
        return family_sections

    shared = family_sections[shared_idx]
    num_products = len(shared.subtotal_per_product)

    def _sum_weights(
        prev: list[Decimal | None], new: list[Decimal | None]
    ) -> tuple[list[Decimal | None], Decimal]:
        # Tel twee weight-lijsten op per product-index; None+None blijft None.
        merged: list[Decimal | None] = []
        total = Decimal("0")
        for i in range(num_products):
            p = prev[i] if i < len(prev) else None
            w = new[i] if i < len(new) else None
            if p is None and w is None:
                merged.append(None)
                continue
            s = (p or Decimal("0")) + (w or Decimal("0"))
            merged.append(s)
            total += s
        return merged, total

    merged_ingredients: list[FamilySectionIngredient] = list(shared.ingredients)
    name_to_index: dict[str, int] = {ing.name: i for i, ing in enumerate(merged_ingredients)}
    for wpos in wrapper_positions:
        for ing in family_sections[wpos].ingredients:
            if ing.name in name_to_index:
                prev_ing = merged_ingredients[name_to_index[ing.name]]
                w, tot = _sum_weights(prev_ing.weights_per_product, ing.weights_per_product)
                merged_ingredients[name_to_index[ing.name]] = FamilySectionIngredient(
                    name=ing.name, weights_per_product=w, total=tot
                )
            else:
                name_to_index[ing.name] = len(merged_ingredients)
                merged_ingredients.append(ing)

    merged_refs: list[ChildReference] = list(shared.child_refs)
    ref_index: dict[tuple[str, str], int] = {
        (r.label, r.role): i for i, r in enumerate(merged_refs)
    }
    for wpos in wrapper_positions:
        for ref in family_sections[wpos].child_refs:
            if ref.role == "basisdeeg":
                continue
            key = (ref.label, ref.role)
            if key in ref_index:
                # Zelfde sub-recept via meerdere wrappers (bv. Cereal-Soaker via Cereal én
                # Stok-Cereal): weights per product optellen, niet als aparte ref toevoegen.
                prev_ref = merged_refs[ref_index[key]]
                w, tot = _sum_weights(prev_ref.weights, ref.weights)
                merged_refs[ref_index[key]] = ChildReference(
                    label=ref.label, weights=w, total=tot, role=ref.role
                )
            else:
                ref_index[key] = len(merged_refs)
                merged_refs.append(ref)

    new_subtotal: list[Decimal] = []
    for idx in range(num_products):
        per_product = Decimal("0")
        for ing in merged_ingredients:
            iw = ing.weights_per_product[idx] if idx < len(ing.weights_per_product) else None
            if iw is not None:
                per_product += iw
        for ref in merged_refs:
            if ref.role == "afwerking":
                continue
            rw = ref.weights[idx] if idx < len(ref.weights) else None
            if rw is not None:
                per_product += rw
        new_subtotal.append(per_product)

    new_shared = FamilySection(
        label=shared.label,
        role=shared.role,
        prep_notes=shared.prep_notes,
        ingredients=merged_ingredients,
        child_refs=merged_refs,
        subtotal_per_product=new_subtotal,
    )

    wrapper_set = set(wrapper_positions)
    result: list[FamilySection] = []
    for i, s in enumerate(family_sections):
        if i in wrapper_set:
            continue
        result.append(new_shared if i == shared_idx else s)
    return result


def _family_key(
    recipe_id: int | None,
    basisdeeg_links: dict[int, tuple[int, str]],
    basis_targets: dict[int, str],
    shared_recipe_names: dict[int, str],
    prep_product: PreparationProduct,
) -> tuple[int | str, str]:
    """De familie-sleutel voor een product, in prioriteit:
    basisdeeg-koppeling > basisdeeg-target > gedeeld recept (meerdere producten) > los."""
    basis = basisdeeg_links.get(recipe_id) if recipe_id is not None else None
    if basis is not None:
        return basis
    if recipe_id is not None and recipe_id in basis_targets:
        return (recipe_id, basis_targets[recipe_id])
    if recipe_id is not None and recipe_id in shared_recipe_names:
        return (recipe_id, shared_recipe_names[recipe_id])
    return (f"loose:{prep_product.product_id}", prep_product.product_name)


def group_families(prep_ctx: PreparationContext, tenant: Tenant) -> list[ProductFamily]:
    """Groepeer producten per basisdeeg-familie bovenop een PreparationContext.

    Producten die via RecipeComposition (role='basisdeeg') naar hetzelfde
    basisdeeg-recept wijzen, horen in dezelfde familie. Producten zonder
    basisdeeg krijgen elk een eigen eenpersoons-familie.

    Binnen elke familie zijn producten alfabetisch op productnaam gesorteerd
    voor een stabiele kolomvolgorde tussen dagen. Families zelf zijn ook
    alfabetisch gesorteerd op label.

    Secties worden hergebruikt uit prep_ctx.preparation_sections en
    production_sections (gededupliceerd op identity): per familie gefilterd op
    de eigen product-indices. Secties zonder data voor de familie vallen weg.
    """
    if not prep_ctx.products:
        return []

    product_ids = [p.product_id for p in prep_ctx.products]
    product_recipe, basisdeeg_links, basis_targets = _collect_basisdeeg_map(product_ids, tenant)

    # Meerdere producten die DIRECT hetzelfde recept delen (zonder basisdeeg-koppeling)
    # horen ook in een familie - bv. een deeg dat in meerdere vormen wordt gebakken
    # (Pain Gris als brood, stokbrood en epi). Zonder dit kreeg elk product een eigen
    # loose-familie en bleven ze als losse recepten staan. Label = de recept-naam.
    recipe_counts = Counter(product_recipe.values())
    shared_recipe_names: dict[int, str] = {}
    shared_ids = [
        rid
        for rid, n in recipe_counts.items()
        if n > 1 and rid not in basisdeeg_links and rid not in basis_targets
    ]
    if shared_ids:
        for rid, name in Recipe.objects.filter(id__in=shared_ids, tenant=tenant).values_list(
            "id", "name"
        ):
            shared_recipe_names[rid] = name

    groups: dict[tuple[int | str, str], list[tuple[int, PreparationProduct]]] = {}
    for idx, prep_product in enumerate(prep_ctx.products):
        recipe_id = product_recipe.get(prep_product.product_id)
        key = _family_key(
            recipe_id, basisdeeg_links, basis_targets, shared_recipe_names, prep_product
        )
        groups.setdefault(key, []).append((idx, prep_product))

    all_sections: list[PreparationSection] = []
    seen_section_ids: set[int] = set()
    for section in list(prep_ctx.preparation_sections) + list(prep_ctx.production_sections):
        if id(section) in seen_section_ids:
            continue
        seen_section_ids.add(id(section))
        all_sections.append(section)

    families: list[ProductFamily] = []
    for key, members in groups.items():
        members_sorted = sorted(members, key=lambda m: m[1].product_name)
        family_indices = [idx for idx, _ in members_sorted]
        family_products = [_build_family_product(p) for _, p in members_sorted]

        key_tag, label = key
        basis_recipe_name = label if isinstance(key_tag, int) else ""

        family_sections: list[FamilySection] = []
        for section in all_sections:
            fs = _build_family_section(section, family_indices)
            if fs is not None:
                family_sections.append(fs)

        family_sections = _merge_wrapper_sections(family_sections, basis_recipe_name)

        families.append(
            ProductFamily(
                label=label,
                basis_recipe_name=basis_recipe_name,
                products=family_products,
                sections=family_sections,
            )
        )

    families.sort(key=lambda f: f.label)
    return families
