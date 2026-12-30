"""Parity-bewaker: editor-pad == etiket-pad voor de ingredientendeclaratie.

Naast de allergenen (zie ``test_allergen_parity.py``) is de ingredienten-DECLARATIE
- de wettelijke opsomming op het etiket, zwaarste eerst, allergenen in hoofdletters -
ook een EU 1169/2011-veld dat door twee aparte functies wordt opgebouwd:

- Pad A (etiket): ``recipes.services.recipe_declarations.generate_ingredient_declaration``
  voedt het webshop-etiket via product-sync. Bouwt de declaratie uit
  ``calculation_result.totals_per_ingredient`` (gewicht per ingredient-naam).
- Pad B (editor): ``recipes.services.calc.integrations._generate_declaration`` voedt de
  live editor/sheet via ``compute_full_result(...).ingredient_declaration``.

Beide gebruiken vandaag DEZELFDE rekenmotor (``recipe_calc.calculate``
delegeert sinds de engine-migratie naar ``compute_full_result``), dus dezelfde grammen,
dezelfde tiebreaker (``-gewicht, naam``) en dezelfde opmaak. Het risico zit in
onderhoud-drift tussen de twee declaratie-bouwers. Deze test pint ze aan elkaar op
recepten met duidelijk verschillende ingredient-gewichten (zodat afronding de volgorde
niet kan omklappen). Drift faalt hier in CI voordat het op een etiket belandt.

Buiten scope: de percentage-fallback (``generate_ingredient_declaration_from_percentages``,
gebruikt als een recept geen ``final_weight`` heeft) loopt NIET via de engine en is een
aparte tweeling - kandidaat voor een eigen bewaker.

Wijzig je een van beide declaratie-bouwers: draai deze test (zie de comment-verwijzing
boven beide functies).
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from recipes.constants import ComponentRole, IngredientCategory
from recipes.models import Ingredient, Recipe
from recipes.services.calc.integrations import compute_full_result
from recipes.services.calc.payload_io import build_payload_from_recipe
from recipes.services.recipe_create import (
    ComponentInput,
    IngredientInput,
    create_recipe,
    create_recipe_with_components,
)
from recipes.services.recipe_declarations import generate_ingredient_declaration
from recipes.tests.stuk_van_het_recept import per_stuk


def _ordered_from_html(html: str) -> list[str]:
    """Parse de declaratie-HTML naar een geordende lijst tokens.

    Een allergeen-token is ``<strong>NAAM</strong>`` (NAAM in hoofdletters), een
    gewoon token is ``naam`` (kleine letters). Beide paden bouwen exact deze opmaak,
    dus de geparste lijst is direct vergelijkbaar met Pad B's ``parts``-tuple.
    """
    tokens: list[str] = []
    for raw in html.split(", "):
        token = raw.strip()
        if not token:
            continue
        if token.startswith("<strong>") and token.endswith("</strong>"):
            tokens.append(token[len("<strong>") : -len("</strong>")])
        else:
            tokens.append(token)
    return tokens


class DeclarationParityTests(MadeFlowTestCase):
    """Pad A (etiket) en Pad B (editor) moeten een identieke declaratie opbouwen."""

    def setUp(self) -> None:
        super().setUp()
        # Pre-create met exacte allergeen-data (zie test_allergen_parity: de
        # create-service vult allergenen automatisch voor nieuwe ingredienten).
        self.tarwebloem = Ingredient.objects.create(
            tenant=self.tenant,
            name="PT-Tarwebloem",
            category=IngredientCategory.BLOEM,
            allergens=["gluten"],
        )
        self.water = Ingredient.objects.create(
            tenant=self.tenant,
            name="PT-Water",
            category=IngredientCategory.VLOEISTOF,
            allergens=[],
        )
        self.melk = Ingredient.objects.create(
            tenant=self.tenant,
            name="PT-Melk",
            category=IngredientCategory.VLOEISTOF,
            allergens=["milk"],
        )
        self.zout = Ingredient.objects.create(
            tenant=self.tenant,
            name="PT-Zout",
            category=IngredientCategory.OVERIG,
            allergens=[],
        )

    # -- helpers ----------------------------------------------------------

    def _path_a(self, recipe: Recipe) -> list[str]:
        """Pad A: etiket-declaratie via de legacy-calc-service (delegeert naar engine)."""
        calc_result = per_stuk(recipe, quantity=1)
        return _ordered_from_html(generate_ingredient_declaration(recipe, calc_result))

    def _path_b(self, recipe: Recipe) -> list[str]:
        """Pad B: editor-declaratie via de engine."""
        payload = build_payload_from_recipe(recipe, quantity=1, piece_weight=Decimal("100"))
        return list(compute_full_result(payload).ingredient_declaration.parts)

    def _assert_parity(self, recipe: Recipe) -> list[str]:
        """Assert dat beide paden een identieke geordende declaratie geven; geeft hem terug."""
        a = self._path_a(recipe)
        b = self._path_b(recipe)
        self.assertEqual(a, b, f"declaratie loopt uiteen voor {recipe.name}")
        return a

    # -- recept-bouwers ---------------------------------------------------

    def _flat_recipe(self) -> Recipe:
        """Plat recept met duidelijk verschillende gewichten (geen volgorde-tie)."""
        return create_recipe(
            tenant=self.tenant,
            name="PD-Plat",
            final_weight=Decimal("500"),
            ingredients=[
                IngredientInput(
                    ingredient_name=self.tarwebloem.name,
                    percentage=Decimal("100"),
                    is_flour=True,
                    display_order=0,
                ),
                IngredientInput(
                    ingredient_name=self.water.name,
                    percentage=Decimal("60"),
                    is_flour=False,
                    display_order=1,
                ),
                IngredientInput(
                    ingredient_name=self.melk.name,
                    percentage=Decimal("20"),
                    is_flour=False,
                    display_order=2,
                ),
                IngredientInput(
                    ingredient_name=self.zout.name,
                    percentage=Decimal("2"),
                    is_flour=False,
                    display_order=3,
                ),
            ],
        )

    def _nested_recipe(self) -> Recipe:
        """Genest recept: parent wrapt een child dat de ingredienten binnenbrengt."""
        child = create_recipe(
            tenant=self.tenant,
            name="PD-Voordeeg",
            final_weight=Decimal("300"),
            ingredients=[
                IngredientInput(
                    ingredient_name=self.tarwebloem.name,
                    percentage=Decimal("100"),
                    is_flour=True,
                    display_order=0,
                ),
                IngredientInput(
                    ingredient_name=self.melk.name,
                    percentage=Decimal("15"),
                    is_flour=False,
                    display_order=1,
                ),
            ],
        )
        return create_recipe_with_components(
            tenant=self.tenant,
            name="PD-Brood-Genest",
            final_weight=Decimal("800"),
            ingredients=None,
            components=[
                ComponentInput(
                    child_recipe_id=child.id,
                    role=ComponentRole.VOORBEREIDING,
                    # Een ouder zonder eigen meel: het subrecept in gram, anders weigert aanmaken een
                    # deeg met percentages zonder meel (productowner 9 dec "1a").
                    amount_grams=Decimal("500"),
                    display_order=0,
                ),
            ],
        )

    # -- tests ------------------------------------------------------------

    def test_declaration_parity_across_recipe_shapes(self) -> None:
        """Pad A == Pad B (geordende declaratie) op plat en genest, plus niet-vacuous."""
        flat_parts = self._assert_parity(self._flat_recipe())
        nested_parts = self._assert_parity(self._nested_recipe())

        # Inhoudelijke verankering: zwaarste eerst, allergenen in hoofdletters.
        self.assertEqual(flat_parts, ["PT-TARWEBLOEM", "pt-water", "PT-MELK", "pt-zout"])

        # Niet-vacuous: de bewaker mag niet vacuum-slagen op een lege/triviale declaratie.
        all_parts = flat_parts + nested_parts
        self.assertTrue(
            any(token.isupper() for token in all_parts),
            "geen enkel allergeen vetgedrukt - test oefent de bolding niet",
        )
        self.assertTrue(
            any(not token.isupper() for token in all_parts),
            "geen enkel gewoon ingredient - test oefent het onderscheid niet",
        )
        self.assertGreaterEqual(
            len(flat_parts), 2, "platte declaratie te kort om volgorde te toetsen"
        )
