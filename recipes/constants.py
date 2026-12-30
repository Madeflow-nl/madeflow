"""
Constants and choices for the recipes app.
"""

from __future__ import annotations

from django.utils.translation import gettext_lazy


class IngredientCategory:
    """Ingredient category choices."""

    BLOEM = "bloem"
    VLOEISTOF = "vloeistof"
    VET = "vet"
    ZOUT = "zout"
    GIST_DESEM = "gist_desem"
    OVERIG = "overig"

    CHOICES = [
        (BLOEM, "Bloem/Meel"),
        (VLOEISTOF, "Vloeistof"),
        (VET, "Vet"),
        (ZOUT, "Zout"),
        (GIST_DESEM, "Gist/Desem"),
        (OVERIG, "Overig"),
    ]


class IngredientUnit:
    """Ingredient unit choices."""

    KG = "kg"
    G = "g"
    L = "L"
    ML = "ml"
    STUKS = "stuks"

    CHOICES = [
        (KG, "kg"),
        (G, "g"),
        (L, "L"),
        (ML, "ml"),
        (STUKS, "stuks"),
    ]

    DEFAULT = G


class ComponentRole:
    """Recipe composition role choices."""

    VOORBEREIDING = "voorbereiding"
    AFWERKING = "afwerking"
    BASISDEEG = "basisdeeg"
    OVERIG = "overig"

    CHOICES = [
        (VOORBEREIDING, "Voorbereiding"),
        (AFWERKING, "Afwerking"),
        (BASISDEEG, "Basisdeeg"),
        (OVERIG, "Overig"),
    ]

    DEFAULT = VOORBEREIDING


class Rekenwijze:
    """Hoe een deeg of een koppeling rekent (ADR-0027). Leeg = nog niet vastgelegd: de
    rekenmotor leidt de modus dan af uit de gevulde velden, zoals vóór het veld."""

    PCT = "pct"
    GRAM = "gram"
    REST = "rest"
    ONBEPAALD = ""

    RECEPT_CHOICES = [
        (PCT, "Percentage van het meel"),
        (GRAM, "Gewicht naar verhouding"),
    ]
    KOPPEL_CHOICES = [
        (PCT, "Percentage van het meel"),
        (GRAM, "Gewicht naar verhouding"),
        (REST, "De rest van de batch (basisdeeg)"),
    ]


class InputMode:
    """Input mode choices for recipe ingredients."""

    PCT = "pct"
    GRAM = "gram"

    CHOICES = [
        (PCT, "Percentage"),
        (GRAM, "Gram"),
    ]

    DEFAULT = PCT


class Uitgang:
    """Voorraad-uitgang van een maak-artikel: hoe het recept de voorraad verlaat."""

    VERKOOP = "verkoop"
    VERBRUIK = "verbruik"

    CHOICES = [
        (VERKOOP, "Verkoop (per stuk)"),
        (VERBRUIK, "Verbruik (per gram)"),
    ]

    DEFAULT = VERKOOP


class VoorraadEenheid:
    """Eenheid waarin de voorraad van een maak-artikel wordt geteld."""

    STUKS = "stuks"
    GRAM = "gram"

    CHOICES = [
        (STUKS, "Stuks"),
        (GRAM, "Gram"),
    ]

    DEFAULT = STUKS


class RecipeCategory:
    """Recipe category choices for grouping on the list page."""

    BROOD = "brood"
    GEBAK = "gebak"
    ZOET = "zoet"
    VOORDEEG = "voordeeg"
    AFWERKING = "afwerking"
    OVERIG = "overig"

    CHOICES = [
        (BROOD, "Brood"),
        (GEBAK, "Gebak"),
        (ZOET, "Zoet"),
        (VOORDEEG, "Voordeeg"),
        (AFWERKING, "Afwerking"),
        (OVERIG, "Overig"),
    ]

    DEFAULT = OVERIG


def guess_category(name: str) -> str:
    """
    Guess ingredient category based on name.
    Case-insensitive matching with compound word support.

    Matches keywords that appear:
    - As a whole word ("bloem" in "bloem")
    - At the end of a compound word ("bloem" in "Tarwebloem")
    - At the start followed by non-letter ("meel" in "meel type 550")

    But NOT in the middle of compound words:
    - "bloem" should NOT match "zonnebloempitten"
    """
    import re

    name_lower = name.lower()

    # Helper to check if any keyword matches at word end or as standalone
    def matches_keyword(keywords: list[str]) -> bool:
        for kw in keywords:
            # Match keyword that:
            # 1. Is at the end of a word (compound suffix like "Tarwebloem")
            # 2. Is a standalone word
            # Pattern: keyword followed by end of string OR non-letter
            pattern = rf"{re.escape(kw)}(?:$|[^a-z])"
            if re.search(pattern, name_lower):
                return True
        return False

    # Order matters: first match wins
    if matches_keyword(["bloem", "meel", "volkoren"]):
        return IngredientCategory.BLOEM
    if matches_keyword(["water", "melk", "h2o", "karnemelk"]):
        return IngredientCategory.VLOEISTOF
    if matches_keyword(["desem", "gist"]):
        return IngredientCategory.GIST_DESEM
    if matches_keyword(["boter", "olie", "margarine"]):
        return IngredientCategory.VET
    if matches_keyword(["zout"]):
        return IngredientCategory.ZOUT
    return IngredientCategory.OVERIG


# Seed recipe categories: (name, color, display_order) tuples
SEED_RECIPE_CATEGORIES: list[tuple[str, str, int]] = [
    ("Brood", "#5a8a4a", 1),
    ("Gebak", "#c49a3c", 2),
    ("Zoet", "#d07030", 3),
    ("Voordeeg", "#4e7a96", 4),
    ("Afwerking", "#9a8d7e", 5),
    ("Overig", "#8a7e6e", 6),
]


def seed_recipe_categories(tenant: object) -> dict[str, object]:
    """
    Create default RecipeCategory records for a tenant.

    Uses get_or_create for idempotency.
    Returns a dict mapping category name to RecipeCategory instance.
    """
    from recipes.models import RecipeCategory as RecipeCategoryModel

    categories: dict[str, object] = {}
    for name, color, display_order in SEED_RECIPE_CATEGORIES:
        cat, _created = RecipeCategoryModel.objects.get_or_create(
            tenant=tenant,
            name=name,
            defaults={"color": color, "display_order": display_order},
        )
        categories[name] = cat
    return categories


# Seed ingredients: (name, category, allergens) tuples
SEED_INGREDIENTS: list[tuple[str, str, list[str]]] = [
    ("Tarwebloem", IngredientCategory.BLOEM, ["gluten"]),
    ("Tarwebloem Type 550", IngredientCategory.BLOEM, []),
    ("Speltmeel", IngredientCategory.BLOEM, ["gluten"]),
    ("Speltbloem", IngredientCategory.BLOEM, ["gluten"]),
    ("Roggemeel", IngredientCategory.BLOEM, ["gluten"]),
    ("Patentbloem", IngredientCategory.BLOEM, ["gluten"]),
    ("Volkorenmeel", IngredientCategory.BLOEM, []),
    ("Water", IngredientCategory.VLOEISTOF, []),
    ("Water / H2O", IngredientCategory.VLOEISTOF, []),
    ("Melk", IngredientCategory.VLOEISTOF, ["milk"]),
    ("Boter", IngredientCategory.VET, []),
    ("Olijfolie", IngredientCategory.VET, []),
    ("Zout", IngredientCategory.ZOUT, []),
    ("Speltdesem", IngredientCategory.GIST_DESEM, ["gluten"]),
    ("Tarwedesem", IngredientCategory.GIST_DESEM, []),
    ("Roggedesem", IngredientCategory.GIST_DESEM, ["gluten"]),
    ("Roggedesem-starter", IngredientCategory.GIST_DESEM, ["gluten"]),
    ("Bakkersgist", IngredientCategory.GIST_DESEM, []),
    ("Droge gist", IngredientCategory.GIST_DESEM, []),
    ("Suiker", IngredientCategory.OVERIG, []),
    ("Eieren", IngredientCategory.OVERIG, ["eggs"]),
    ("Lijnzaad", IngredientCategory.OVERIG, []),
    ("pompoenpit", IngredientCategory.OVERIG, []),
    ("sesamzaad", IngredientCategory.OVERIG, ["sesame"]),
    ("Speltzaad", IngredientCategory.OVERIG, ["gluten"]),
    ("Zonnebloempitten", IngredientCategory.OVERIG, ["gluten"]),
]


# De oude sleutel ``batch_gewicht`` (de kuip, PLAN_RECEPT_STUK_OF_BATCH besluit 1c) bestaat niet
# meer; het batchgewicht is nu ``batch_g`` (veld Batchgewicht, R16e). Een oud open scherm of een
# agent die de oude sleutel nog stuurt, krijgt deze melding in plaats van stilte (R16i deel 1a).
MELDING_GEEN_BATCHGEWICHT = gettext_lazy(
    "Het oude veld batch_gewicht bestaat niet meer; het batchgewicht heet nu batch_g "
    "(Batchgewicht). Herlaad de pagina."
)
