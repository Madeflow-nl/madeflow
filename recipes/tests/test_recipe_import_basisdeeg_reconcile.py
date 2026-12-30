"""Reconciliatie-GATE (wrapper-extra-percentage, COMMIT_5).

Bewaakt het %-model: een variant-recept = basisdeeg (rest-gewicht) + een extra als
**percentage van de hoofddeeg-bloem**. De GATE eist dat de wrapper **lineair meeschaalt**:
elke ingredient (incl. de extra) is k x de qty-1-waarde, het totaal == k x target, en de
kostprijs/massabalans volgen de geschaalde grammen (`assert_scales_linearly`). Dit vangt
de oorspronkelijke bug - een extra die als vaste grammen bleef hangen en NIET meeschaalde
(de `test_vaste_gram_extra_schaalt_niet`-contrast toont dat gedrag expliciet).

Dekt twee paden: een hand-gebouwde %-wrapper, en het volle import-pad (gram-based raw ->
confirm -> wrapper met de extra als percentage, COMMIT_3). Checkplan-beslissing (1)
"hetzelfde is hetzelfde": niet asserten tegen oude losse getallen; de assertie is interne
consistentie (schaalt + reconcilieert). Deterministisch: geen live AI/klok.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from unittest import mock

from django.contrib.auth.models import User

from core.test_base import MadeFlowTestCase
from recipes.constants import ComponentRole
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.models_import import RecipeImport
from recipes.services.recipe_calc import CalculationResult, calculate
from recipes.services.recipe_import.confirm import confirm_import
from recipes.services.recipe_import.match import normalize_name

_W = Decimal("900")  # calc-final_weight voor de wrapper
_SOAKER_G = Decimal("90")  # vaste extra-grammen (voor de contrast-test)


def _ing(
    recipe: Recipe, ingredient: Ingredient, pct: str, *, is_flour: bool = False, order: int = 0
) -> None:
    RecipeIngredient.objects.create(
        recipe=recipe,
        ingredient=ingredient,
        percentage=Decimal(pct),
        input_mode="pct",
        is_flour=is_flour,
        display_order=order,
    )


class BasisdeegReconcileTests(MadeFlowTestCase):
    """wrapper-vorm == inlined vorm op grammen, kostprijs en massabalans-verbruik."""

    def setUp(self) -> None:
        super().setUp()
        self.superuser = User.objects.create_superuser("rec_super", "r@x.nl", "pw123456")
        # Ingredienten met kostprijs zodat de kostprijs-som echt iets toetst.
        self.speltmeel = Ingredient.objects.create(
            tenant=self.tenant, name="Recon Meel A", category="bloem", cost_per_kg=Decimal("2.50")
        )
        self.speltbloem = Ingredient.objects.create(
            tenant=self.tenant, name="Recon Meel B", category="bloem", cost_per_kg=Decimal("2.20")
        )
        self.lijnzaad = Ingredient.objects.create(
            tenant=self.tenant, name="Recon Zaad", category="overig", cost_per_kg=Decimal("4.00")
        )
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")
        self.zout.cost_per_kg = Decimal("0.50")
        self.zout.save(update_fields=["cost_per_kg"])

        # Gedeeld voordeeg (de dubbeltel-val: het zit in het basisdeeg).
        self.voordeeg = Recipe.objects.create(
            tenant=self.tenant, name="Spelt Voordeeg", final_weight=None
        )
        _ing(self.voordeeg, self.speltbloem, "100", is_flour=True, order=0)
        _ing(self.voordeeg, self.water, "100", order=1)

        # Basisdeeg-bron (Liberté): twee bloemen + water + zout + het voordeeg.
        self.liberte = Recipe.objects.create(
            tenant=self.tenant, name="Liberté-bron", final_weight=None
        )
        _ing(self.liberte, self.speltmeel, "41.80", is_flour=True, order=0)
        _ing(self.liberte, self.speltbloem, "58.20", is_flour=True, order=1)
        _ing(self.liberte, self.water, "54.48", order=2)
        _ing(self.liberte, self.zout, "2.30", order=3)
        RecipeComposition.objects.create(
            parent_recipe=self.liberte,
            child_recipe=self.voordeeg,
            role=ComponentRole.VOORBEREIDING,
            percentage=Decimal("20"),
            display_order=0,
        )

        # Verdringende extra (Soaker), met grammen zodat het een vast rest-gewicht verdringt.
        self.soaker = Recipe.objects.create(tenant=self.tenant, name="Soaker", final_weight=None)
        _ing(self.soaker, self.lijnzaad, "100", order=0)
        _ing(self.soaker, self.water, "80", order=1)

    # --- helpers -----------------------------------------------------------------
    def _id_totals(self, result: CalculationResult) -> dict[int, Decimal]:
        """Verbruikte grammen per ingredient-id (exact wat de massabalans optelt:
        sourcing/services/massabalans._verbruik_per_ingredient)."""
        out: dict[int, Decimal] = {}
        for comp in result.components:
            for ing in comp.ingredients:
                out[ing.ingredient_id] = out.get(ing.ingredient_id, Decimal("0")) + ing.grams
        return out

    def _cost_from_id_totals(self, id_totals: dict[int, Decimal]) -> Decimal:
        """Kostprijs uit per-ingredient-grammen, één keer afgerond (zoals _compute_cost)."""
        total = Decimal("0")
        for ing_id, grams in id_totals.items():
            cpk = Ingredient.objects.get(pk=ing_id).cost_per_kg
            if cpk is not None:
                total += cpk * grams / Decimal("1000")
        return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def assert_scales_linearly(self, wrapper: Recipe, final_weight: Decimal) -> None:
        """De wrapper schaalt lineair: elke ingredient (incl. de extra) is k x de
        qty-1-waarde, het totaal == k x target, en de kostprijs klopt met de grammen.
        Vangt een niet-schalende (vaste-gram) extra: die zou bij k>1 ver achterblijven."""
        base = self._id_totals(calculate(recipe=wrapper, quantity=1, stuksgewicht=final_weight))
        for k in (2, 5):
            res = calculate(recipe=wrapper, quantity=k, stuksgewicht=final_weight)
            ids = self._id_totals(res)
            self.assertEqual(set(ids), set(base), "ingredient-set wijzigt bij opschalen")
            for ing_id, grams in ids.items():
                # Tolerantie absorbeert geneste cent-afronding; een vaste extra zou
                # tientallen grammen afwijken en hier dus falen.
                self.assertAlmostEqual(grams, base[ing_id] * k, delta=Decimal("0.10"))
            self.assertAlmostEqual(sum(ids.values()), final_weight * k, delta=Decimal("0.10"))
            # Kostprijs (en massabalans) volgen de geschaalde grammen.
            self.assertEqual(res.total_cost, self._cost_from_id_totals(ids))

    def _build_pct_wrapper(self, *, soaker_pct: Decimal, name: str = "Variant-pct") -> Recipe:
        """NIEUWE model: basisdeeg (rest-gewicht) + extra als PERCENTAGE van de
        hoofddeeg-bloem (schaalt mee)."""
        wrapper = Recipe.objects.create(tenant=self.tenant, name=name, final_weight=None)
        RecipeComposition.objects.create(
            parent_recipe=wrapper,
            child_recipe=self.liberte,
            role=ComponentRole.BASISDEEG,
            percentage=None,
            amount_grams=None,
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=wrapper,
            child_recipe=self.soaker,
            role=ComponentRole.AFWERKING,
            percentage=soaker_pct,
            amount_grams=None,
            display_order=1,
        )
        return wrapper

    def _build_gram_wrapper(self, *, soaker_grams: Decimal, name: str = "Variant-gram") -> Recipe:
        """OUDE model (vaste-gram-extra) - contrast: schaalt NIET."""
        wrapper = Recipe.objects.create(tenant=self.tenant, name=name, final_weight=None)
        RecipeComposition.objects.create(
            parent_recipe=wrapper,
            child_recipe=self.liberte,
            role=ComponentRole.BASISDEEG,
            percentage=None,
            amount_grams=None,
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=wrapper,
            child_recipe=self.soaker,
            role=ComponentRole.AFWERKING,
            percentage=None,
            amount_grams=soaker_grams,
            display_order=1,
        )
        return wrapper

    # --- tests -------------------------------------------------------------------
    def test_pct_extra_schaalt_lineair(self) -> None:
        wrapper = self._build_pct_wrapper(soaker_pct=Decimal("20"))
        self.assert_scales_linearly(wrapper, _W)
        # De extra is een echte minderheid (basisdeeg niet weggeknepen).
        r = calculate(recipe=wrapper, quantity=1, stuksgewicht=_W)
        zaad = r.totals_per_ingredient.get("Recon Zaad", Decimal("0"))
        self.assertGreater(zaad, Decimal("0"))
        self.assertLess(zaad, _W * Decimal("0.3"))

    def test_vaste_gram_extra_schaalt_niet(self) -> None:
        """Contrast + regressie-vanger: een vaste-gram-extra blijft op zijn grammen hangen
        bij opschalen - precies de fout die het %-model oplost en die de GATE moet zien."""
        wrapper = self._build_gram_wrapper(soaker_grams=_SOAKER_G)
        z1 = calculate(recipe=wrapper, quantity=1, stuksgewicht=_W).totals_per_ingredient.get(
            "Recon Zaad"
        )
        z5 = calculate(recipe=wrapper, quantity=5, stuksgewicht=_W).totals_per_ingredient.get(
            "Recon Zaad"
        )
        self.assertEqual(z1, z5)  # vast -> schaalt NIET

    @mock.patch("recipes.services.recipe_import.confirm.log_activity")
    def test_golden_import_wrapper_structuur_en_reconcile(self, _log: mock.Mock) -> None:
        """Het volle pad: een 'X = bestaand deeg + extra'-import (raw met basisdeeg-payload
        zoals COMMIT_3 die schrijft) -> confirm -> wrapper. Structuur (0 dubbele basis,
        GEEN eigen voordeeg-link, 1 basisdeeg, 1 extra) + numerieke reconciliatie."""
        raw = {
            "components": [
                {
                    "name": "BD Soaker",
                    "ingredients": [
                        {
                            "ingredient_name": "Recon Zaad",
                            "percentage": None,
                            "amount_grams": float(_SOAKER_G),
                            "unit": "g",
                            "is_flour": False,
                            "source_text": "Lijnzaad",
                            "confidence": "hoog",
                        }
                    ],
                    "components": [],
                    "total_pct": None,
                    "confidence": "hoog",
                    "source_cells": None,
                    "preparation_steps": [],
                    "notes": "",
                    "sanity": None,
                    "role": "voorbereiding",
                }
            ],
            "recipes": [
                {
                    "name": "Pain Germe-import",
                    "ingredients": [
                        {
                            "ingredient_name": "Recon Meel A",
                            "percentage": None,
                            "amount_grams": 1000,
                            "unit": "g",
                            "is_flour": True,
                            "source_text": "Speltmeel 1000",
                            "confidence": "hoog",
                        }
                    ],
                    "components": [
                        {"child_name": "Spelt Voordeeg", "role": "voorbereiding"},
                        {"child_name": "BD Soaker", "role": "voorbereiding"},
                    ],
                    "total_pct": None,
                    "confidence": "hoog",
                    "source_cells": None,
                    "preparation_steps": [],
                    "notes": "",
                    "sanity": None,
                    "role": None,
                }
            ],
            # COMMIT_3-vorm: gedekte sublaag in links + basisdeeg-payload.
            "links": {normalize_name("Spelt Voordeeg"): self.voordeeg.id},
            "basisdeeg": {
                normalize_name("Pain Germe-import"): {
                    "target": self.liberte.id,
                    "covered": [normalize_name("Spelt Voordeeg")],
                    "extras": ["BD Soaker"],
                }
            },
        }
        imp = RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="germe.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse=raw,
        )
        confirm_import(imp, actor=self.superuser)
        wrapper = Recipe.objects.for_tenant(self.tenant).get(name="Pain Germe-import")

        # Structuur: 0 eigen ingredienten, geen eigen voordeeg-link, 1 basisdeeg, Soaker.
        self.assertEqual(wrapper.recipe_ingredients.count(), 0)
        self.assertFalse(wrapper.components.filter(child_recipe=self.voordeeg).exists())
        basisdeeg = wrapper.components.filter(role=ComponentRole.BASISDEEG)
        self.assertEqual(basisdeeg.count(), 1)
        self.assertEqual(basisdeeg.get().child_recipe_id, self.liberte.id)
        self.assertTrue(wrapper.components.filter(child_recipe__name="BD Soaker").exists())

        # C3: de extra is als PERCENTAGE van de hoofddeeg-bloem opgeslagen (90 g / 1000 g
        # bloem = 9%), geen vaste grammen -> en schaalt dus mee.
        soaker_comp = wrapper.components.get(child_recipe__name="BD Soaker")
        self.assertEqual(soaker_comp.percentage, Decimal("9.00"))
        self.assertIsNone(soaker_comp.amount_grams)
        self.assert_scales_linearly(wrapper, _W)
