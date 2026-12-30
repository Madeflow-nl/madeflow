"""Service-test voor ``nested_compositions_for_display``.

Deze helper is de engine-bron achter de detailpagina: hij levert de geneste
sub-recepten met grammen GESCHAALD volgens de reken-engine (engine is leidend),
i.p.v. de rauwe opgeslagen compositie-grammen. Zo is "verbruikt" op de
detailpagina gelijk aan "gemaakt". De diepte-parametrische invariant zelf staat
in ``test_calc_nested_regression.py``; deze test borgt het service-gedrag plus
de fail-safe.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from core.test_base import MadeFlowTestCase
from recipes.services.recipe_calc import (
    get_all_nested_compositions,
    nested_compositions_for_display,
)
from recipes.tests.stuk_van_het_recept import per_stuk
from recipes.tests.test_calc_nested_regression import _build_linear_nested


def _totals_by_id(infos: list) -> dict[int, Decimal]:  # type: ignore[type-arg]
    """Som de getoonde grammen per geneste component (op recipe_id)."""
    return {
        info.recipe_id: sum(
            (Decimal(str(ing["amount_grams"])) for ing in info.ingredients), Decimal("0")
        )
        for info in infos
    }


class NestedCompositionsForDisplayTests(MadeFlowTestCase):
    """`nested_compositions_for_display` toont engine-grammen, valt veilig terug."""

    def test_grammen_volgen_de_engine_niet_raw(self) -> None:
        """De getoonde grammen zijn de engine-geschaalde waarden (gemaakt), niet
        de rauwe compositie-grammen."""
        root, _ = _build_linear_nested(self.tenant, nested_levels=2, prefix="SVC")

        made = {
            comp.recipe_id: sum((ir.grams for ir in comp.ingredients), Decimal("0"))
            for comp in per_stuk(root, quantity=1).components
        }
        raw = _totals_by_id(get_all_nested_compositions(root.id))
        shown = _totals_by_id(nested_compositions_for_display(root))

        cents = Decimal("0.01")
        # Niet-vacuous: de fixture schaalt écht, dus raw wijkt af van de engine.
        self.assertNotEqual(
            {k: v.quantize(cents) for k, v in raw.items()},
            {k: made[k].quantize(cents) for k in raw},
            "fixture schaalt niet - test bewijst niets",
        )
        # Getoond == engine (gemaakt), op elke geneste component.
        self.assertTrue(shown)
        for rid, total in shown.items():
            self.assertEqual(
                total.quantize(cents),
                made[rid].quantize(cents),
                f"getoonde grammen voor component {rid} volgen de engine niet",
            )

    def test_failsafe_zonder_final_weight_valt_terug_op_raw(self) -> None:
        """Zonder batch is er geen schaal te bepalen: de helper geeft de
        rauwe structuur terug (nooit een lege boom, nooit NaN/negatief)."""
        root, _ = _build_linear_nested(self.tenant, nested_levels=2, prefix="SVCFS")
        root.final_weight = None
        root.save(update_fields=["final_weight"])

        # R16f: de schaal is de batch; zonder batch (geen enkel gewicht) blijft de boom rauw.
        with patch("recipes.services.calc.bereken.standaardbatch_g", return_value=None):
            shown = nested_compositions_for_display(root)
        raw = get_all_nested_compositions(root.id)

        self.assertTrue(shown, "fail-safe mag geen lege boom geven")
        self.assertEqual(_totals_by_id(shown), _totals_by_id(raw))

    def test_zelfde_ingredient_op_twee_regels_krijgt_per_regel_zijn_eigen_grammen(self) -> None:
        """Water en weekwater in één subrecept: elke regel toont zijn eigen engine-grammen.

        Op ingrediënt gesleuteld kregen beide regels de grammen van de laatste.
        """
        from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient

        bloem = Ingredient.objects.create(tenant=self.tenant, name="Bloem R", category="meel")
        water = Ingredient.objects.create(tenant=self.tenant, name="Water R", category="vloeistof")
        sub = Recipe.objects.create(tenant=self.tenant, name="R Weking", input_mode="gram")
        for order, (ing, grams, ww) in enumerate(
            [(bloem, "100", False), (water, "80", False), (water, "20", True)]
        ):
            RecipeIngredient.objects.create(
                recipe=sub,
                ingredient=ing,
                amount_grams=Decimal(grams),
                input_mode="gram",
                is_flour=ing is bloem,
                is_weekwater=ww,
                display_order=order,
            )
        root = Recipe.objects.create(
            tenant=self.tenant,
            name="R Brood",
            input_mode="gram",
            final_weight=Decimal("1200"),
            default_quantity=1,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        RecipeIngredient.objects.create(
            recipe=root,
            ingredient=bloem,
            amount_grams=Decimal("1000"),
            input_mode="gram",
            is_flour=True,
        )
        RecipeComposition.objects.create(
            parent_recipe=root, child_recipe=sub, role="voorbereiding", amount_grams=Decimal("200")
        )

        (info,) = nested_compositions_for_display(root)

        self.assertEqual([ing["amount_grams"] for ing in info.ingredients], [100.0, 80.0, 20.0])


class GenestRegelTests(MadeFlowTestCase):
    """``genest_regel`` geeft dezelfde regel als ``get_all_nested_compositions`` (R14e)."""

    def test_gelijk_aan_de_regels_van_de_boom(self) -> None:
        from recipes.models import RecipeIngredient
        from recipes.services.recipe_allergens import genest_regel

        root, _ = _build_linear_nested(self.tenant, nested_levels=2, prefix="GR")
        for info in get_all_nested_compositions(root.id):
            rijen = RecipeIngredient.objects.filter(recipe_id=info.recipe_id).order_by(
                "display_order"
            )
            self.assertEqual([genest_regel(ri) for ri in rijen], info.ingredients)
