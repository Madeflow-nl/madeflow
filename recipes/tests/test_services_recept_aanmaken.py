"""Aanmaken van een recept uit de invoer van het scherm, en het voorbeeld daarvan (ADR-0027)."""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, Recipe
from recipes.serializers import RecipeCreateSerializer
from recipes.services.recept_aanmaken import maak_recept
from recipes.services.rekenblad import rekenblad
from recipes.services.rekenblad_voorbeeld import voorbeeld_nieuw


def invoer(**extra: Any) -> dict[str, Any]:
    data = {
        "name": "Nieuw stokbrood",
        "input_mode": "pct",
        "default_quantity": 12,
        "ingredients": [
            {"ingredient_name": "Tarwebloem", "percentage": "100", "is_flour": True},
            {"ingredient_name": "Water", "percentage": "68"},
            {"ingredient_name": "Zout", "percentage": "2"},
        ],
        "components": [],
        **extra,
    }
    serializer = RecipeCreateSerializer(data=data)
    assert serializer.is_valid(), serializer.errors
    return dict(serializer.validated_data)


class MaakReceptTests(MadeFlowTestCase):
    def test_alleen_regels(self) -> None:
        recept = maak_recept(self.tenant, invoer())
        self.assertEqual(recept.recipe_ingredients.count(), 3)
        self.assertEqual(recept.default_quantity, 12)
        self.assertEqual(recept.input_mode, "pct")

    def test_regels_en_koppeling(self) -> None:
        voordeeg = maak_recept(self.tenant, invoer(name="Poolish"))
        recept = maak_recept(
            self.tenant,
            invoer(components=[{"child_recipe_id": voordeeg.pk, "percentage": "20"}]),
        )
        self.assertEqual(recept.components.count(), 1)

    def test_alleen_koppeling(self) -> None:
        voordeeg = maak_recept(self.tenant, invoer(name="Poolish"))
        recept = maak_recept(
            self.tenant,
            invoer(
                ingredients=[], components=[{"child_recipe_id": voordeeg.pk, "amount_grams": "500"}]
            ),
        )
        self.assertEqual(recept.recipe_ingredients.count(), 0)
        self.assertEqual(recept.components.count(), 1)


class VoorbeeldNieuwTests(MadeFlowTestCase):
    def test_gelijk_aan_wat_aanmaken_bewaart_en_niets_blijft_achter(self) -> None:
        recepten = Recipe.objects.count()
        ingredienten = Ingredient.objects.count()
        blad = voorbeeld_nieuw(self.tenant, invoer())
        self.assertEqual(Recipe.objects.count(), recepten)
        self.assertEqual(Ingredient.objects.count(), ingredienten)

        echt = rekenblad(maak_recept(self.tenant, invoer()))
        gram = sorted((r["naam"], r["gram"]) for rs in blad["regels"].values() for r in rs)
        self.assertEqual(
            gram, sorted((r["naam"], r["gram"]) for rs in echt["regels"].values() for r in rs)
        )
        self.assertEqual(blad["batch"], echt["batch"])
        # R16e: alleen procenten en geen stuksgewicht (geen invoer meer): geen gewicht (regel 7).
        self.assertIsNone(blad["batch"])

    def test_weigering_van_aanmaken(self) -> None:
        with self.assertRaises(ValidationError):
            voorbeeld_nieuw(
                self.tenant,
                invoer(
                    ingredients=[
                        {"ingredient_name": "Tarwebloem", "percentage": "60", "is_flour": True},
                    ]
                ),
            )

    def test_met_nieuw_subrecept_gelijk_aan_aanmaken(self) -> None:
        sub = {
            "new_recipe": {
                "name": "Poolish nieuw",
                "ingredients": [
                    {"ingredient_name": "Tarwebloem", "percentage": "100", "is_flour": True},
                    {"ingredient_name": "Water", "percentage": "100"},
                ],
            },
            "percentage": "30",
        }
        recepten = Recipe.objects.count()
        blad = voorbeeld_nieuw(self.tenant, invoer(components=[sub]))
        self.assertEqual(Recipe.objects.count(), recepten)
        echt = rekenblad(maak_recept(self.tenant, invoer(components=[sub])))

        def grammen(b: dict[str, Any]) -> list[Any]:
            return sorted((r["naam"], r["gram"]) for rs in b["regels"].values() for r in rs)

        self.assertEqual(grammen(blad), grammen(echt))
        self.assertEqual(len(blad["regels"]), 2)


def _gram_invoer(**extra: Any) -> dict[str, Any]:
    """Bolletjes zoals de bakker ze typt: 1.000 g bloem, 600 g water, 80 g boter (1.680 g)."""
    return invoer(
        input_mode="gram",
        default_quantity=20,
        ingredients=[
            {"ingredient_name": "Tarwebloem", "amount_grams": "1000", "is_flour": True},
            {"ingredient_name": "Water", "amount_grams": "600"},
            {"ingredient_name": "Boter", "amount_grams": "80"},
        ],
        **extra,
    )


class NieuwPerStukBlijftPerStukTests(MadeFlowTestCase):
    """Besluit productowner 8 dec (5a): per stuk aangemaakt blijft per stuk; batch = som van de grammen."""

    def test_per_stuk_gekozen_blijft_per_stuk(self) -> None:
        from decimal import Decimal

        recept = maak_recept(self.tenant, _gram_invoer(batch_invoer=False))
        self.assertFalse(recept.batch_invoer)
        self.assertEqual(recept.batch_g, Decimal("1680"))
        self.assertEqual(recept.default_quantity, 20)
        blad = rekenblad(recept)
        gram = sorted(r["gram"] for rs in blad["regels"].values() for r in rs)
        self.assertEqual(blad["batch"], 1680)  # het scherm toont wat er getypt is
        self.assertEqual(gram, [80, 600, 1000])

    def test_per_stuk_met_koppeling_blijft_per_stuk(self) -> None:
        from decimal import Decimal

        voordeeg = maak_recept(self.tenant, invoer(name="Poolish"))
        recept = maak_recept(
            self.tenant,
            _gram_invoer(
                batch_invoer=False,
                components=[{"child_recipe_id": voordeeg.pk, "amount_grams": "320"}],
            ),
        )
        self.assertFalse(recept.batch_invoer)
        self.assertEqual(recept.batch_g, Decimal("2000"))

    def test_per_batch_gekozen_wordt_per_batch(self) -> None:
        from decimal import Decimal

        recept = maak_recept(self.tenant, _gram_invoer(batch_invoer=True))
        self.assertTrue(recept.batch_invoer)
        self.assertEqual(recept.batch_g, Decimal("1680"))

    def test_zonder_keuze_het_gedrag_van_voor_5a(self) -> None:
        recept = maak_recept(self.tenant, _gram_invoer())
        self.assertTrue(recept.batch_invoer)  # alle grammen = de batch (regel 5 dec)

    def test_create_recipe_per_stuk(self) -> None:
        from decimal import Decimal

        from recipes.services.recipe_create import IngredientInput, create_recipe

        recept = create_recipe(
            self.tenant,
            "Bolletje",
            [
                IngredientInput(
                    "Tarwebloem", amount_grams=Decimal("1000"), input_mode="gram", is_flour=True
                ),
                IngredientInput(
                    "Water", amount_grams=Decimal("680"), input_mode="gram", display_order=1
                ),
            ],
            default_quantity=20,
            per_stuk=True,
        )
        self.assertFalse(recept.batch_invoer)
        self.assertEqual(recept.batch_g, Decimal("1680"))
        self.assertEqual(recept.default_quantity, 20)


class PerStukStandTests(MadeFlowTestCase):
    def test_som_en_stand(self) -> None:
        from decimal import Decimal

        from recipes.services.recipe_create import (
            IngredientInput,
            per_stuk_stand,
            som_van_de_grammen,
        )

        regels = [
            IngredientInput("Bloem", amount_grams=Decimal("1000")),
            IngredientInput("Water", amount_grams=Decimal("680")),
        ]
        self.assertEqual(som_van_de_grammen(regels, []), Decimal("1680"))
        self.assertIsNone(
            som_van_de_grammen([IngredientInput("Zout", percentage=Decimal("2"))], [])
        )
        self.assertEqual(per_stuk_stand(True, True, None, regels, []), (False, Decimal("1680")))
        self.assertEqual(per_stuk_stand(False, True, None, regels, []), (True, None))
        # Een getypte batch (import) wint van de som.
        self.assertEqual(
            per_stuk_stand(True, True, Decimal("900"), regels, []), (False, Decimal("900"))
        )
