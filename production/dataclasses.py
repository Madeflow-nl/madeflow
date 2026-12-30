"""
Dataclasses for multi-day production context.

These dataclasses form the central data model used by matrix view, PDF export,
and future API endpoints. Recipe data fields are None by default and populated
by ProductionRecipeService (commit 4).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from recipes.services.recipe_calc import ComponentResult


@dataclass
class TotalData:
    """Aggregated totals for order, stock, and combined."""

    order: int = 0
    stock: int = 0
    total: int = 0


@dataclass(frozen=True)
class PuntAantal:
    """Interne aantallen voor één eigen verkooppunt (naam van het punt, niet de systeemklant)."""

    naam: str
    aantal: int


@dataclass
class DayQuantities:
    """Per-day quantities for a single product.

    ``order_qty`` is alles wat besteld is, interne bestellingen voor eigen
    verkooppunten inbegrepen: ovenscherm, productielijst en matrix bakken het
    allemaal. ``intern_qty`` is het interne deel daarvan, ``klant_qty`` de rest.
    """

    order_qty: int = 0
    stock_qty: int = 0
    total: int = 0
    intern_qty: int = 0
    intern_per_punt: tuple[PuntAantal, ...] = ()
    # Deeg ligt vast en er is meer besteld dan het deeg geeft: zelf erbij bakken.
    buiten_deeg: int = 0

    @property
    def klant_qty(self) -> int:
        """Besteld door klanten: alles besteld min de interne bestellingen."""
        return self.order_qty - self.intern_qty


@dataclass
class ProductData:
    """Production data for a single product across multiple days."""

    product_id: int
    product_name: str
    has_recipe: bool
    weight_grams: int | None
    per_day: dict[date, DayQuantities]
    grand_total: TotalData
    recipe_data: Any | None = None
    parent_id: int | None = None
    is_variant: bool = False
    display_order: int = 0


@dataclass
class CategoryData:
    """Production data grouped by product category."""

    name: str
    display_order: int
    products: list[ProductData]
    day_totals: dict[date, TotalData]
    category_grand_total: TotalData


@dataclass
class ProductionWarning:
    """Warning generated during production context building."""

    product_name: str
    message: str


@dataclass
class ProductionContext:
    """Complete multi-day production context.

    Central data structure used by matrix view, PDF export, and API.
    """

    days: list[date]
    categories: list[CategoryData]
    day_totals: dict[date, TotalData]
    grand_total: TotalData
    warnings: list[ProductionWarning] = field(default_factory=list)
    recipe_data: Any | None = None
    # Receptversies (ADR-0023): recepten waarvoor deze bereiding NIET met de geplande versie
    # rekent ({"recept", "datum", "reden"}); matrix en werkvel tonen ze bovenaan.
    versiewissels: list[dict[str, str]] = field(default_factory=list)
    # Herleidbaarheid (B12): product_id -> nummer van de receptversie waarmee gerekend is.
    receptversies: dict[int, int] = field(default_factory=dict)


@dataclass
class IngredientData:
    """Single ingredient with calculated weight."""

    name: str
    amount_grams: Decimal
    category: str


@dataclass
class RecipeProductData:
    """Recipe calculation result attached to a single product."""

    recipe_name: str
    quantity: int
    ingredients: list[IngredientData]


@dataclass
class ProductionRecipeData:
    """Aggregated recipe data across all products in the production context."""

    ingredient_totals: dict[str, Decimal]
    ingredient_totals_by_category: dict[str, list[tuple[str, Decimal]]]


@dataclass
class CopyRegel:
    """Wat kopiëren met een product doet: nieuw, overschreven (oud -> nieuw), gelijk
    (het doel heeft al dezelfde extra) of overgeslagen (gearchiveerd)."""

    product_id: int
    naam: str
    status: str  # "nieuw" | "overschreven" | "gelijk" | "overgeslagen"
    nieuw: int
    oud: int | None = None


@dataclass
class CopyResult:
    """Result of a stock production copy operation."""

    copied: int = 0
    overwritten: int = 0
    skipped_archived: int = 0
    # Het doel had al precies dezelfde extra: kopiëren verandert daar niets.
    unchanged: int = 0
    # Per product wat er gebeurt (of bij een voorbeeld: zou gebeuren), op naam.
    regels: list[CopyRegel] = field(default_factory=list)


@dataclass
class PreparationProduct:
    """Product met productie-aantallen voor bereidingsoverzicht."""

    product_id: int
    product_name: str
    quantity: int
    weight_g: int
    portioneergewicht_g: int
    portion_weight_g: int | None = None
    batch_count: int | None = None
    versie: int | None = None


@dataclass
class ChildReference:
    """Referentie-rij naar een sub-recept in het bereidingsoverzicht.

    Toont het subtotaalgewicht van een direct child-recept per product.
    Bijv. "↑ Speltdesem (24u)" met gewichten [25g, 20g, -, 45g].
    """

    label: str
    weights: list[Decimal | None]
    total: Decimal
    role: str = ""


@dataclass
class PreparationSection:
    """Sectie in het bereidingsoverzicht (1 component of hoofddeeg/afwerking)."""

    label: str
    prep_notes: str
    components: list[ComponentResult | None]
    child_refs: list[ChildReference] = field(default_factory=list)


@dataclass
class PreparationContext:
    """Volledige context voor bereidingsoverzicht PDF."""

    products: list[PreparationProduct]
    preparation_sections: list[PreparationSection]
    production_sections: list[PreparationSection]
    date_from: date
    date_to: date
    bakery_name: str


@dataclass
class FamilyProduct:
    """Product binnen een receptfamilie op de proceskaart."""

    product_id: int
    product_name: str
    short_name: str
    quantity: int
    weight_g: int
    dough_weight_g: int
    portion_weight_g: int | None = None
    batch_count: int | None = None
    versie: int | None = None


@dataclass
class FamilySectionIngredient:
    """Ingrediënt-regel binnen een FamilySection met per-product gewichten."""

    name: str
    weights_per_product: list[Decimal | None]
    total: Decimal


@dataclass
class FamilySection:
    """Sectie binnen een ProductFamily (voorbereiding, hoofddeeg of afwerking).

    Kolommen zijn vast per familie: ook producten zonder data behouden een
    lege kolom. subtotal_per_product volgt de family-productvolgorde.
    """

    label: str
    role: str
    prep_notes: str
    ingredients: list[FamilySectionIngredient]
    child_refs: list[ChildReference]
    subtotal_per_product: list[Decimal]


@dataclass
class ProductFamily:
    """Groep producten die een basisdeeg delen (of één los recept).

    Voor losse recepten (zonder basisdeeg) bevat de familie één product en
    is basis_recipe_name leeg. Voor gedeelde-basisdeeg families is label
    de basisdeeg-naam (bijv. "Zondag").
    """

    label: str
    basis_recipe_name: str
    products: list[FamilyProduct]
    sections: list[FamilySection]


@dataclass
class DagkaartProduct:
    """Product-regel op de dagkaart productlijst."""

    product_name: str
    quantity: int
    weight_g: int
    dough_weight_g: int


@dataclass
class DagkaartIngredientBreakdown:
    """'Waarvan'-regel: familie-label + gewicht voor één ingrediënt."""

    label: str
    amount_g: Decimal


@dataclass
class DagkaartIngredient:
    """Ingrediënt-regel op de afweeglijst met optionele familie-uitsplitsing."""

    name: str
    total_g: Decimal
    breakdown: list[DagkaartIngredientBreakdown]


@dataclass
class DagkaartIngredientGroup:
    """Categorie-groep op de afweeglijst (bloem, vloeistof, zout/gist, overig)."""

    category: str
    ingredients: list[DagkaartIngredient]


@dataclass
class DagkaartProcessStep:
    """Genummerde stap in de procesvolgorde (legacy; nu per cluster)."""

    number: int
    label: str


@dataclass
class DagkaartProcessCluster:
    """Gegroepeerde procesvolgorde-cluster (bv. 'Desems', 'Voordegen').

    De baker ziet eerst het cluster-type (wat voor soort stap), dan de
    concrete sub-items. Dat voorkomt de 27-stappen-lijst van v1.
    """

    label: str
    role: str
    steps: list[str]


@dataclass
class DagkaartSummary:
    """Summary-bar bovenaan de dagkaart."""

    product_count: int
    total_pieces: int
    total_dough_kg: Decimal
    preparation_count: int


@dataclass
class DagkaartContext:
    """Volledige context voor dagkaart PDF (A4 portrait, pagina 1)."""

    date_from: date
    date_to: date
    bakery_name: str
    summary: DagkaartSummary
    products: list[DagkaartProduct]
    ingredient_groups: list[DagkaartIngredientGroup]
    process_clusters: list[DagkaartProcessCluster]
    # Receptversies (ADR-0023): zinnen over recepten die niet met de geplande versie rekenen.
    versiewissels: list[str] = field(default_factory=list)
