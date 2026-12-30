"""Rekenblad en voorbeeld van een open proef (ADR-0027): de proef rekent via de server.

Wat het scherm tijdens het wijzigen van een proef toont, moet precies zijn wat "proef opslaan"
bewaart en wat het scherm daarna bij het openen van die proef laat zien.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import transaction

from core.models import ActivityLog
from recipes.models import Ingredient, RecipeIngredient
from recipes.services.recept_proef import (
    bewaar_proef,
    maak_nieuwe_ingredienten,
    maak_proef,
    proefstand,
    versie_in_gebruik,
)
from recipes.services.recept_versie import bouw_snapshot
from recipes.services.recipe_create import ComponentInput, IngredientInput
from recipes.services.rekenblad import rekenblad
from recipes.services.rekenblad_voorbeeld import rekenblad_van_versie, voorbeeld_proef
from recipes.tests.test_services_recept_versie import VersieBasis


class ProefBasis(VersieBasis):
    """Brood met een desem met regels; structuur zoals de proef-opslagview hem maakt."""

    def setUp(self) -> None:
        super().setUp()
        RecipeIngredient.objects.create(
            recipe=self.desem,
            ingredient=self.bloem,
            amount_grams=Decimal("500"),
            percentage=Decimal("100"),
            is_flour=True,
        )
        RecipeIngredient.objects.create(
            recipe=self.desem,
            ingredient=self.water,
            amount_grams=Decimal("500"),
            percentage=Decimal("100"),
            display_order=1,
        )

    def _structuur(self, water: str, desem_water: str | None = None, extra: str = "") -> Any:
        regels = [
            IngredientInput("V-bloem", Decimal("100"), Decimal("3800"), "pct", True),
            IngredientInput("V-water", Decimal(water), None, "pct", display_order=1),
        ]
        if extra:
            regels.append(IngredientInput(extra, Decimal("2"), None, "pct", display_order=2))
        structuur: dict[str, Any] = {
            "name": "V-brood",
            "input_mode": "pct",
            "ingredient_inputs": regels,
            "component_inputs": [
                ComponentInput(
                    child_recipe_id=self.desem.pk,
                    role="voorbereiding",
                    amount_grams=Decimal("939"),
                    percentage=Decimal("24.71"),
                )
            ],
            "preparation_steps": [{"instruction": "Kneden", "duration_minutes": 10}],
        }
        if desem_water is not None:
            structuur["modified_child_recipes"] = [
                {
                    "recipe_id": self.desem.pk,
                    "ingredients": [
                        {"ingredient_name": "V-bloem", "amount_grams": "500", "is_flour": True},
                        {"ingredient_name": "V-water", "amount_grams": desem_water},
                    ],
                }
            ]
        return structuur


class RekenbladProefTests(ProefBasis):
    def test_voorbeeld_is_wat_proef_opslaan_daarna_toont(self) -> None:
        proef = maak_proef(self.brood, "meer water")
        structuur = self._structuur("78", desem_water="600")

        blad = voorbeeld_proef(proef, structuur, {"batch_g": Decimal("7000")})
        bewaar_proef(proef, structuur, {"batch_g": Decimal("7000")})

        self.assertEqual(blad, rekenblad_van_versie(proef))
        water = [r for r in blad["regels"][f"0/{self.brood.pk}"] if r["naam"] == "V-water"][0]
        self.assertAlmostEqual(water["percentage"], 78.0)

    def test_voorbeeld_laat_niets_achter(self) -> None:
        proef = maak_proef(self.brood, "meer water")
        live, desem = bouw_snapshot(self.brood), bouw_snapshot(self.desem)
        snapshot, logs = proef.snapshot, ActivityLog.objects.count()

        voorbeeld_proef(proef, self._structuur("78", desem_water="600", extra="V-zout"), None)

        proef.refresh_from_db()
        self.assertEqual((bouw_snapshot(self.brood), bouw_snapshot(self.desem)), (live, desem))
        self.assertEqual(proef.snapshot, snapshot)
        self.assertEqual(ActivityLog.objects.count(), logs)
        self.assertFalse(Ingredient.objects.filter(tenant=self.tenant, name="V-zout").exists())
        self.assertFalse(proef.kindproeven.exists())

    def test_voorbeeld_bouwt_voort_op_de_opgeslagen_proef(self) -> None:
        proef = maak_proef(self.brood, "nattere desem")
        bewaar_proef(proef, self._structuur("70", desem_water="600"))

        # Alleen het hoofddeeg gewijzigd: de desem blijft op de stand van de proef (kindproef).
        blad = voorbeeld_proef(proef, self._structuur("75"), None)

        desem = {r["naam"]: r["gram"] for r in blad["regels"][f"{self.brood.pk}/{self.desem.pk}"]}
        self.assertGreater(desem["V-water"], desem["V-bloem"])

    def test_rekenblad_van_de_versie_in_gebruik_is_het_live_rekenblad(self) -> None:
        self.assertEqual(rekenblad_van_versie(versie_in_gebruik(self.brood)), rekenblad(self.brood))

    def test_rekenblad_van_een_proef_raakt_live_niet(self) -> None:
        proef = maak_proef(self.brood, "meer water")
        bewaar_proef(proef, self._structuur("80"))
        live = rekenblad(self.brood)

        blad = rekenblad_van_versie(proef)

        self.assertNotEqual(blad, live)
        self.assertEqual(rekenblad(self.brood), live)


class ProefstandTests(ProefBasis):
    """De bouwstenen die proefopslag en voorbeeld delen."""

    def test_proefstand_zet_de_invoer_in_de_tabellen_tot_de_aanroeper_terugdraait(self) -> None:
        proef = maak_proef(self.brood, "meer water")
        live = bouw_snapshot(self.brood)
        try:
            with transaction.atomic(), proefstand(proef, self._structuur("81"), {}) as recept:
                water = recept.recipe_ingredients.get(ingredient=self.water)
                self.assertEqual(water.percentage, Decimal("81"))
                raise RuntimeError("terug")
        except RuntimeError:
            pass
        self.assertEqual(bouw_snapshot(self.brood), live)

    def test_maak_nieuwe_ingredienten_maakt_alleen_onbekende_namen(self) -> None:
        voor = Ingredient.objects.filter(tenant=self.tenant).count()
        maak_nieuwe_ingredienten(self.brood, self._structuur("70", extra="V-zout"))
        self.assertEqual(Ingredient.objects.filter(tenant=self.tenant).count(), voor + 1)
        self.assertTrue(Ingredient.objects.filter(tenant=self.tenant, name="V-zout").exists())
