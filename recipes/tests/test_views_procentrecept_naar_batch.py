"""Een procentrecept omzetten naar per batch, met wat het scherm na de wissel stuurt.

Melding van een bakker (4 dec 2026): Croissantdeeg in procenten, "per batch" gekozen, en de
server weigerde met "dit recept heeft geen gram-regels". Het scherm stuurde de lege opgeslagen
grammen. Sinds de fix stuurt het per regel het opgeslagen percentage plus het vastgelegde gram
(``static/js/sheets/common/io.js``, ``ingredientValues``); deze test bewaakt dat de server die
vorm aanneemt en het stuksgewicht afleidt.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, Recipe, RecipeIngredient


class ProcentreceptNaarBatchTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client.force_login(self.user)
        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Testcroissant",
            final_weight=Decimal("80"),
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
            default_quantity=1,
            input_mode="pct",
        )
        self.regels = [("Tarwebloem", Decimal("100"), True), ("Zout", Decimal("2"), False)]
        for volgorde, (naam, pct, meel) in enumerate(self.regels):
            RecipeIngredient.objects.create(
                recipe=self.recipe,
                ingredient=Ingredient.objects.get(tenant=self.tenant, name=naam),
                percentage=pct,
                is_flour=meel,
                display_order=volgorde,
            )

    def _structuur(self, grammen: list[str | None]) -> dict[str, object]:
        self.recipe.refresh_from_db()
        return {
            "name": self.recipe.name,
            "loaded_updated_at": self.recipe.updated_at.isoformat(),
            "input_mode": "pct",
            "ingredients": [
                {
                    "ingredient_name": naam,
                    "percentage": str(pct),
                    "amount_grams": gram,
                    "is_flour": meel,
                    "display_order": volgorde,
                }
                for volgorde, ((naam, pct, meel), gram) in enumerate(
                    zip(self.regels, grammen, strict=True)
                )
            ],
            "components": [],
        }

    def _post(self, deel: str, data: dict[str, object]) -> int:
        response = self.client.post(
            f"/recipes/api/recipes/{self.recipe.pk}/{deel}/",
            data=data,
            content_type="application/json",
        )
        return int(response.status_code)

    def test_vastgelegde_grammen_maken_de_wissel_naar_per_batch_mogelijk(self) -> None:
        # 80 g deeg in de verhouding 100 : 2, zoals het scherm het na de wissel stuurt.
        self.assertEqual(self._post("structure-update", self._structuur(["78.43", "1.57"])), 200)
        self.assertEqual(
            self._post("production-update", {"default_quantity": 1, "batch_invoer": True}), 200
        )
        self.recipe.refresh_from_db()
        self.assertTrue(self.recipe.batch_invoer)
        self.assertEqual(self.recipe.final_weight, Decimal("80.00"))
        percentages = list(
            self.recipe.recipe_ingredients.order_by("display_order").values_list(
                "percentage", flat=True
            )
        )
        self.assertEqual(percentages, [Decimal("100.00"), Decimal("2.00")])

    def test_zonder_grammen_lukt_de_wissel_op_de_batch_v_batch(self) -> None:
        """Sinds R6f (``ZetPerBatch`` via pas_toe): de batch is wat het scherm toont (80 g), ook
        als de regels alleen percentages bewaren (P1)."""
        self.assertEqual(self._post("structure-update", self._structuur([None, None])), 200)
        self.assertEqual(
            self._post("production-update", {"default_quantity": 1, "batch_invoer": True}), 200
        )
        self.recipe.refresh_from_db()
        self.assertTrue(self.recipe.batch_invoer)
        self.assertEqual(self.recipe.batch_g, Decimal("80.00"))
        self.assertEqual(self.recipe.final_weight, Decimal("80.00"))


class ProcentreceptMetVoordeegNaarBatchTests(MadeFlowTestCase):
    """Per batch op een procentrecept met een voordeeg (bakkersproef 5 dec 2026).

    De server eist bij batch-invoer een gewicht op elk onderdeel. Het scherm stuurde voor een
    voordeeg alleen het percentage, dus opslaan werd geweigerd met "'Spelt voordeeg' heeft er
    geen". Sinds de fix stuurt het scherm na de wissel ook het vastgelegde koppelgewicht mee;
    deze test bewaakt dat de server die vorm aanneemt en het stuksgewicht afleidt.
    """

    def setUp(self) -> None:
        super().setUp()
        from recipes.models import RecipeComposition

        self.client.force_login(self.user)
        bloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.voordeeg = Recipe.objects.create(tenant=self.tenant, name="Testvoordeeg")
        RecipeIngredient.objects.create(
            recipe=self.voordeeg, ingredient=bloem, percentage=Decimal("100"), is_flour=True
        )
        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Testbrood met voordeeg",
            final_weight=Decimal("800"),
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
            default_quantity=1,
            input_mode="pct",
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe, ingredient=bloem, percentage=Decimal("100"), is_flour=True
        )
        RecipeComposition.objects.create(
            parent_recipe=self.recipe,
            child_recipe=self.voordeeg,
            role="voorbereiding",
            percentage=Decimal("27.5"),
        )

    def _structuur(self, koppelgewicht: str | None) -> dict[str, object]:
        self.recipe.refresh_from_db()
        koppel: dict[str, object] = {
            "child_recipe_id": self.voordeeg.pk,
            "role": "voorbereiding",
            "percentage": "27.5",
            "display_order": 0,
        }
        if koppelgewicht is not None:
            koppel["amount_grams"] = koppelgewicht
        return {
            "name": self.recipe.name,
            "loaded_updated_at": self.recipe.updated_at.isoformat(),
            "input_mode": "pct",
            "ingredients": [
                {
                    "ingredient_name": "Tarwebloem",
                    "percentage": "100",
                    "amount_grams": "627.45",
                    "is_flour": True,
                    "display_order": 0,
                }
            ],
            "components": [koppel],
        }

    def _post(self, deel: str, data: dict[str, object]) -> Any:
        return self.client.post(
            f"/recipes/api/recipes/{self.recipe.pk}/{deel}/",
            data=data,
            content_type="application/json",
        )

    def test_zonder_koppelgewicht_lukt_de_wissel_op_de_batch_v_batch(self) -> None:
        """Sinds R6f: een koppel als percentage is genoeg; de batch staat vast."""
        self.assertEqual(self._post("structure-update", self._structuur(None)).status_code, 200)
        antwoord = self._post("production-update", {"default_quantity": 1, "batch_invoer": True})
        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        self.recipe.refresh_from_db()
        self.assertTrue(self.recipe.batch_invoer)
        self.assertEqual(self.recipe.final_weight, self.recipe.batch_g)

    def test_met_het_vastgelegde_koppelgewicht_lukt_de_wissel(self) -> None:
        self.assertEqual(self._post("structure-update", self._structuur("172.55")).status_code, 200)
        antwoord = self._post("production-update", {"default_quantity": 1, "batch_invoer": True})
        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        self.recipe.refresh_from_db()
        self.assertTrue(self.recipe.batch_invoer)
        # 627,45 g bloem + 172,55 g voordeeg = 800 g voor één stuk.
        self.assertEqual(self.recipe.final_weight, Decimal("800.00"))
        # Het koppel bewaart in een deeg met meel alleen zijn percentage (P1).
        koppel = self.recipe.components.get()
        self.assertEqual(koppel.percentage, Decimal("27.5"))
