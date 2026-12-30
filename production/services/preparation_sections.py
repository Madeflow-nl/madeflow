"""Secties en paginavolgorde uit geladen receptindexen; geen nieuwe berekeningen."""

from decimal import Decimal

from production.dataclasses import ChildReference, PreparationSection
from production.services.preparation_index import PreparationIndex
from recipes.services.recipe_calc import ComponentResult


def _should_show_in_preparation(comp: ComponentResult) -> bool:
    """Bepaal of een component op pagina 1 (voorbereiding) hoort.

    Afwerking-componenten met prep_time_hours verschijnen op pagina 1
    omdat ze vooraf bereid moeten worden (bijv. soaker, ganache).
    Alle voorbereiding-componenten staan sowieso op pagina 1.
    """
    if comp.role == "voorbereiding":
        return True
    if comp.role == "afwerking" and comp.prep_time_hours is not None:
        return True
    if comp.role == "basisdeeg":
        return False  # Basisdeeg hoort op pagina 2 (productie)
    return False


def _sort_preparation_sections(
    sections: list[PreparationSection],
) -> list[PreparationSection]:
    """Sorteer voorbereiding-secties: diepste eerst, dan langste prep_time.

    Sorteerregels:
    1. max_depth DESC (diepste component eerst - desem voor voordeeg)
    2. prep_time_hours DESC (langste eerst bij gelijke depth)
    3. label ASC (alfabetisch als tiebreaker)
    """

    def _sort_key(section: PreparationSection) -> tuple[int, int, str]:
        max_depth = 0
        for comp in section.components:
            if comp is not None:
                max_depth = max(max_depth, comp.depth)
        prep_time = 0
        if section.prep_notes:
            try:
                prep_time = int(section.prep_notes.rstrip("u"))
            except ValueError:
                prep_time = 0
        return (-max_depth, -prep_time, section.label)

    return sorted(sections, key=_sort_key)


def _build_child_reference(
    index: PreparationIndex,
    recipe_id: int,
    child_rid: int,
    num_products: int,
) -> ChildReference | None:
    child_entries = index.recipe_index.get(child_rid, [])
    # De rol en naam horen bij dit parent-recept, niet bij een losse calc-pass.
    child_sample = next(
        (comp for _, comp in child_entries if comp.parent_recipe_id == recipe_id),
        None,
    )
    if child_sample is None:
        child_sample = next((comp for _, comp in child_entries), None)
    if child_sample is None:
        return None
    child_prep = (
        f"{child_sample.prep_time_hours}u" if child_sample.prep_time_hours is not None else ""
    )
    child_label = child_sample.recipe_name
    if child_prep:
        child_label = f"{child_label} ({child_prep})"

    weights: list[Decimal | None] = []
    for pidx in range(num_products):
        prod_comp = index.product_comp_map[pidx].get(child_rid)
        if prod_comp is not None and prod_comp.parent_recipe_id == recipe_id:
            weights.append(index.subtree_totals[pidx].get(child_rid, Decimal("0")))
        else:
            weights.append(None)
    total = sum((w for w in weights if w is not None), Decimal("0"))
    return ChildReference(
        label=child_label, weights=weights, total=total, role=child_sample.role or ""
    )


def _build_section(
    index: PreparationIndex,
    recipe_id: int,
    num_products: int,
) -> PreparationSection | None:
    entries = index.recipe_index[recipe_id]
    sample = entries[0][1]
    # Lege wrappers met non-basisdeeg-kinderen blijven voor family_grouping;
    # een wrapper met alleen basisdeeg voegt niets toe aan de aparte deegsectie.
    if (
        sample.role is None
        and not sample.ingredients
        and not index.parent_nonbasisdeeg_children.get(recipe_id)
    ):
        return None
    components: list[ComponentResult | None] = [None] * num_products
    for prod_idx, comp in entries:
        components[prod_idx] = comp
    child_refs: list[ChildReference] = []
    for child_rid in index.parent_children.get(recipe_id, []):
        ref = _build_child_reference(index, recipe_id, child_rid, num_products)
        if ref is not None:
            child_refs.append(ref)
    return PreparationSection(
        label=sample.recipe_name,
        prep_notes=f"{sample.prep_time_hours}u" if sample.prep_time_hours is not None else "",
        components=components,
        child_refs=child_refs,
    )


def _production_sort_key(section: PreparationSection) -> int:
    sample = next((c for c in section.components if c is not None), None)
    return 1 if sample is not None and sample.role == "afwerking" else 0


def build_preparation_sections(
    index: PreparationIndex,
    num_products: int,
) -> tuple[list[PreparationSection], list[PreparationSection]]:
    """Bouw beide pagina's met dezelfde sectie-instantie waar afwerking overlapt."""
    preparation_sections: list[PreparationSection] = []
    production_sections: list[PreparationSection] = []
    for recipe_id in index.section_order:
        section = _build_section(index, recipe_id, num_products)
        if section is None:
            continue
        sample = index.recipe_index[recipe_id][0][1]
        if _should_show_in_preparation(sample):
            preparation_sections.append(section)
            if sample.role == "afwerking" and sample.prep_time_hours is not None:
                production_sections.append(section)
        else:
            production_sections.append(section)
    preparation_sections = _sort_preparation_sections(preparation_sections)
    production_sections.sort(key=_production_sort_key)
    return preparation_sections, production_sections
