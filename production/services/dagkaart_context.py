"""Builder service voor DagkaartContext.

Verwerkt een ProductionContext + PreparationContext + list[ProductFamily] naar
een flat DagkaartContext die de ReportLab renderer direct kan consumeren.
Hergroepeert bestaande data, doet geen nieuwe DB-queries en roept calculate()
niet opnieuw aan.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from core.models import Tenant
from production.dataclasses import (
    DagkaartContext,
    DagkaartIngredient,
    DagkaartIngredientBreakdown,
    DagkaartIngredientGroup,
    DagkaartProcessCluster,
    DagkaartProduct,
    DagkaartSummary,
    PreparationContext,
    PreparationSection,
    ProductFamily,
    ProductionContext,
)
from production.services.versiewissels import versiewissel_zinnen

_CATEGORY_ORDER = ["bloem", "vloeistof", "vet", "zout", "gist_desem", "overig"]


def _flatten_products(families: list[ProductFamily]) -> list[DagkaartProduct]:
    """Haal alle FamilyProducts uit de families en sorteer op deeggewicht desc."""
    flat: list[DagkaartProduct] = []
    for fam in families:
        for p in fam.products:
            flat.append(
                DagkaartProduct(
                    product_name=p.product_name,
                    quantity=p.quantity,
                    weight_g=p.weight_g,
                    dough_weight_g=p.dough_weight_g,
                )
            )
    flat.sort(key=lambda d: (-d.dough_weight_g, d.product_name))
    return flat


def _family_ingredient_totals(fam: ProductFamily) -> dict[str, Decimal]:
    """Som per ingrediëntennaam over alle secties van een familie."""
    totals: dict[str, Decimal] = {}
    for section in fam.sections:
        for ing in section.ingredients:
            totals[ing.name] = totals.get(ing.name, Decimal("0")) + ing.total
    return totals


def _category_sort_key(cat: str) -> tuple[int, str]:
    """Sorteer in vaste volgorde (bloem, vloeistof, ...), onbekende als laatste."""
    try:
        return (_CATEGORY_ORDER.index(cat), cat)
    except ValueError:
        return (len(_CATEGORY_ORDER), cat)


def _build_ingredient_groups(
    totals_by_category: dict[str, list[tuple[str, Decimal]]],
    families: list[ProductFamily],
) -> list[DagkaartIngredientGroup]:
    """Bouw afweeglijst-groepen met 'waarvan'-uitsplitsing.

    Elke familie (multi-product én 1-product) krijgt een eigen breakdown-regel
    met de familie-label. Zo ziet de baker direct welk los recept welke
    hoeveelheid bijdraagt, in plaats van een samengevatte 'N losse recepten'-
    regel. Sortering binnen breakdown: aflopend op gewicht, dan alfabetisch.
    """
    families_totals: list[tuple[str, dict[str, Decimal]]] = [
        (fam.label, _family_ingredient_totals(fam)) for fam in families
    ]

    groups: list[DagkaartIngredientGroup] = []
    for category in sorted(totals_by_category.keys(), key=_category_sort_key):
        ingredients: list[DagkaartIngredient] = []
        for ing_name, total_g in totals_by_category[category]:
            breakdown: list[DagkaartIngredientBreakdown] = []
            for fam_label, fam_ings in families_totals:
                amount = fam_ings.get(ing_name, Decimal("0"))
                if amount > 0:
                    breakdown.append(DagkaartIngredientBreakdown(label=fam_label, amount_g=amount))
            breakdown.sort(key=lambda b: (-b.amount_g, b.label))
            ingredients.append(
                DagkaartIngredient(name=ing_name, total_g=total_g, breakdown=breakdown)
            )
        groups.append(DagkaartIngredientGroup(category=category, ingredients=ingredients))
    return groups


_SUBCLUSTER_ORDER = ["Desems", "Voordegen", "Soakers", "Kiemen", "Levains", "Mengsels", "Overig"]
_SUBCLUSTER_KEYWORDS: list[tuple[str, str]] = [
    ("desem", "Desems"),
    ("voordeeg", "Voordegen"),
    ("soaker", "Soakers"),
    ("kiemen", "Kiemen"),
    ("levain", "Levains"),
    ("waln", "Mengsels"),
    ("mix", "Mengsels"),
    ("abr", "Mengsels"),
]


def _section_role(section: PreparationSection) -> str:
    """Effectieve rol voor de procesvolgorde-clustering.

    Afwerkings-componenten MET prep_time (bv. Soakers, Kiemen, Walnoot-mix)
    rollen terug naar 'voorbereiding' omdat de baker ze van tevoren moet
    klaarzetten; dat matcht ook het gedrag op pagina 1 van de bereiding-PDF
    (zie `_should_show_in_preparation` in preparation.py).
    """
    sample = next((c for c in section.components if c is not None), None)
    if sample is None:
        return "hoofddeeg"
    if sample.role == "afwerking":
        if section.prep_notes:
            return "voorbereiding"
        return "afwerking"
    if sample.role == "voorbereiding":
        return "voorbereiding"
    return "hoofddeeg"


def _voorbereiding_subcluster(label: str) -> str:
    """Bepaal sub-cluster binnen voorbereiding (Desems/Voordegen/Soakers/...)."""
    lower = label.lower()
    for keyword, cluster in _SUBCLUSTER_KEYWORDS:
        if keyword in lower:
            return cluster
    return "Overig"


def _build_process_clusters(prep_ctx: PreparationContext) -> list[DagkaartProcessCluster]:
    """Groepeer unieke sectie-labels in clusters: Desems, Voordegen, ..., Hoofddegen, Afwerkingen.

    Dit voorkomt de lange 20+ stappen-lijst van v1; de baker ziet in één
    oogopslag welke TYPES stappen er vandaag zijn.
    """
    seen: set[str] = set()
    voorbereidingen: dict[str, list[str]] = {}
    hoofddegen: list[str] = []
    afwerkingen: list[str] = []

    for section in list(prep_ctx.preparation_sections) + list(prep_ctx.production_sections):
        label = section.label
        if section.prep_notes:
            label = f"{label} ({section.prep_notes})"
        if label in seen:
            continue
        seen.add(label)
        role = _section_role(section)
        if role == "afwerking":
            afwerkingen.append(label)
        elif role == "voorbereiding":
            sub = _voorbereiding_subcluster(label)
            voorbereidingen.setdefault(sub, []).append(label)
        else:
            hoofddegen.append(label)

    clusters: list[DagkaartProcessCluster] = []
    for sub in _SUBCLUSTER_ORDER:
        if sub in voorbereidingen:
            clusters.append(
                DagkaartProcessCluster(label=sub, role="voorbereiding", steps=voorbereidingen[sub])
            )
    if hoofddegen:
        clusters.append(
            DagkaartProcessCluster(label="Hoofddegen", role="hoofddeeg", steps=hoofddegen)
        )
    if afwerkingen:
        clusters.append(
            DagkaartProcessCluster(label="Afwerkingen", role="afwerking", steps=afwerkingen)
        )
    return clusters


def build_dagkaart_context(
    production_ctx: ProductionContext,
    preparation_ctx: PreparationContext,
    families: list[ProductFamily],
    tenant: Tenant,
) -> DagkaartContext:
    """Bouw DagkaartContext voor pagina 1 van het bereidingsoverzicht v2.

    Hergroepeert bestaande data uit ProductionContext (ingrediënt-totalen per
    categorie, gevuld door enrich_context_with_recipes), PreparationContext
    (secties voor procesvolgorde) en families (voor productlijst en 'waarvan'
    uitsplitsing). Geen nieuwe DB-queries, geen calc-aanroepen.

    Args:
        production_ctx: Enriched ProductionContext (heeft recipe_data).
        preparation_ctx: PreparationContext (heeft secties + date range).
        families: Output van group_families() uit COMMIT_1.
        tenant: Tenant instance (reserved voor toekomstige branding).

    Returns:
        DagkaartContext klaar voor generate_dagkaart_pdf().
    """
    del tenant  # Gereserveerd voor toekomstige tenant-specifieke velden.
    products = _flatten_products(families)

    total_pieces = sum(p.quantity for p in products)
    total_dough_g = sum((p.dough_weight_g for p in products), 0)
    total_dough_kg = (Decimal(str(total_dough_g)) / Decimal("1000")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )

    totals_by_category: dict[str, list[tuple[str, Decimal]]] = {}
    if production_ctx.recipe_data is not None:
        totals_by_category = production_ctx.recipe_data.ingredient_totals_by_category

    ingredient_groups = _build_ingredient_groups(totals_by_category, families)
    process_clusters = _build_process_clusters(preparation_ctx)

    summary = DagkaartSummary(
        product_count=len(products),
        total_pieces=total_pieces,
        total_dough_kg=total_dough_kg,
        preparation_count=len(preparation_ctx.preparation_sections),
    )

    return DagkaartContext(
        date_from=preparation_ctx.date_from,
        date_to=preparation_ctx.date_to,
        bakery_name=preparation_ctx.bakery_name,
        summary=summary,
        products=products,
        ingredient_groups=ingredient_groups,
        process_clusters=process_clusters,
        versiewissels=versiewissel_zinnen(production_ctx.versiewissels),
    )
