"""Engine-vangnet (C1): component zonder pct én zonder amount_grams verdwijnt niet.

Achtergrond: bij het koppelen van een subrecept aan een bestaand recept tijdens
de AI-import raakte het gewicht (`amount_grams`) kwijt. De engine sloeg dan de
hele tak over (en alles eronder), waardoor het voordeeg + desem onzichtbaar
werden in QV-detail en proceskaart (Pain Germé). Het vangnet laat de engine
terugvallen op het eigen natuurlijke totaalgewicht van het kind, zodat zo'n
kapotte koppeling vanzelf weer rendert (self-healing).

Bewuste grens (fail-closed): een puur-pct kind zonder enig gram-anker levert geen
objectief totaal op -> blijft None -> blijft onzichtbaar (geen gewicht verzinnen).

Direct-geconstrueerde payloads, geen DB. Zie docs/plans/PLAN_RECEPT_IMPORT_KOPPEL_GEWICHT.md (C1).
"""

from __future__ import annotations

from decimal import Decimal

from django.test import SimpleTestCase

from recipes.services.calc.engine import calculate_components
from recipes.services.calc.types import IngredientResult
from recipes.tests.calc_helpers import (
    make_component as _comp,
)
from recipes.tests.calc_helpers import (
    make_ingredient as _ing,
)
from recipes.tests.calc_helpers import (
    make_payload as _payload,
)


def _total(component_ingredients: tuple[IngredientResult, ...]) -> Decimal:
    return sum((ir.grams for ir in component_ingredients), Decimal("0"))


class VangnetAmountGramsTests(SimpleTestCase):
    """De None/None-component (gekoppeld maar gewicht-loos) wordt weer zichtbaar."""

    def test_none_none_component_visible_depth1(self) -> None:
        """Pct-root met een gekoppeld voordeeg zonder pct én zonder grammen:
        het voordeeg verschijnt weer, op zijn eigen natuurlijke totaal (612+612)."""
        p = _payload(
            recipe_id=1,
            piece_weight="1000",
            ingredients=(
                _ing("Bloem", ingredient_id=1, pct="100", is_flour=True, category="bloem"),
                _ing("Water", ingredient_id=2, pct="54.5", category="vloeistof"),
            ),
            components=(
                _comp(
                    "Spelt Voordeeg",
                    "voorbereiding",
                    recipe_id=10,
                    pct=None,
                    grams=None,  # de kapotte koppeling: geen pct, geen grammen
                    ingredients=(
                        _ing(
                            "Speltbloem",
                            ingredient_id=3,
                            grams="612",
                            is_flour=True,
                            category="bloem",
                        ),
                        _ing("Water", ingredient_id=4, grams="612", category="vloeistof"),
                    ),
                ),
            ),
        )
        results = calculate_components(p)

        voordeeg = next((r for r in results if r.recipe_name == "Spelt Voordeeg"), None)
        self.assertIsNotNone(voordeeg, "voordeeg verdween — vangnet greep niet")
        assert voordeeg is not None  # mypy
        self.assertEqual(voordeeg.depth, 1)
        self.assertGreater(float(_total(voordeeg.ingredients)), 0.0)

    def test_none_none_component_visible_depth2(self) -> None:
        """Een geneste desem onder het gewicht-loze voordeeg blijft ook zichtbaar
        (de tak werd vroeger compleet overgeslagen)."""
        speltdesem = _comp(
            "Speltdesem",
            "voorbereiding",
            recipe_id=20,
            pct=None,
            grams=None,
            ingredients=(
                _ing("Desem", ingredient_id=5, grams="113", is_flour=True, category="bloem"),
            ),
        )
        p = _payload(
            recipe_id=1,
            piece_weight="1000",
            ingredients=(
                _ing("Bloem", ingredient_id=1, pct="100", is_flour=True, category="bloem"),
                _ing("Water", ingredient_id=2, pct="54.5", category="vloeistof"),
            ),
            components=(
                _comp(
                    "Spelt Voordeeg",
                    "voorbereiding",
                    recipe_id=10,
                    pct=None,
                    grams=None,
                    ingredients=(
                        _ing(
                            "Speltbloem",
                            ingredient_id=3,
                            grams="612",
                            is_flour=True,
                            category="bloem",
                        ),
                        _ing("Water", ingredient_id=4, grams="612", category="vloeistof"),
                    ),
                    children=(speltdesem,),
                ),
            ),
        )
        results = calculate_components(p)

        names = {r.recipe_name for r in results}
        self.assertIn("Spelt Voordeeg", names)
        self.assertIn("Speltdesem", names, "geneste desem onder kapotte koppeling verdween")

        desem = next(r for r in results if r.recipe_name == "Speltdesem")
        self.assertEqual(desem.depth, 2)
        self.assertGreater(float(_total(desem.ingredients)), 0.0)

    def test_pct_parent_scale_unchanged(self) -> None:
        """Misbruik-scenario: de None/None-component verandert de parent-schaal
        niet (percentage=None telt niet mee in total_pct). De eigen ingrediënten
        van de root zijn identiek met en zonder de kapotte component."""
        root_ingredients = (
            _ing("Bloem", ingredient_id=1, pct="100", is_flour=True, category="bloem"),
            _ing("Water", ingredient_id=2, pct="54.5", category="vloeistof"),
        )
        control = _payload(recipe_id=1, piece_weight="1000", ingredients=root_ingredients)
        broken = _payload(
            recipe_id=1,
            piece_weight="1000",
            ingredients=root_ingredients,
            components=(
                _comp(
                    "Spelt Voordeeg",
                    "voorbereiding",
                    recipe_id=10,
                    pct=None,
                    grams=None,
                    ingredients=(
                        _ing(
                            "Speltbloem",
                            ingredient_id=3,
                            grams="612",
                            is_flour=True,
                            category="bloem",
                        ),
                    ),
                ),
            ),
        )

        control_grams = {
            ir.ingredient_name: ir.grams for ir in calculate_components(control)[0].ingredients
        }
        broken_grams = {
            ir.ingredient_name: ir.grams for ir in calculate_components(broken)[0].ingredients
        }
        self.assertEqual(control_grams, broken_grams)

    def test_pure_pct_child_without_gram_anchor_stays_none(self) -> None:
        """Bewuste grens: een None/None-component waarvan de eigen ingrediënten
        puur-pct zijn (geen gram-anker) levert geen objectief totaal -> blijft
        onzichtbaar (geen verzonnen gewicht)."""
        p = _payload(
            recipe_id=1,
            piece_weight="1000",
            ingredients=(
                _ing("Bloem", ingredient_id=1, pct="100", is_flour=True, category="bloem"),
                _ing("Water", ingredient_id=2, pct="54.5", category="vloeistof"),
            ),
            components=(
                _comp(
                    "Pct Voordeeg",
                    "voorbereiding",
                    recipe_id=10,
                    pct=None,
                    grams=None,
                    ingredients=(
                        _ing("Bloem", ingredient_id=3, pct="100", is_flour=True, category="bloem"),
                        _ing("Water", ingredient_id=4, pct="100", category="vloeistof"),
                    ),
                ),
            ),
        )
        results = calculate_components(p)
        names = {r.recipe_name for r in results}
        self.assertNotIn("Pct Voordeeg", names)
