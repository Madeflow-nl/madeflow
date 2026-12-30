"""Tests voor proeven (ADR-0023, COMMIT_B4)."""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

from recipes.models import Recipe
from recipes.models_versie import RecipeVersionStatus
from recipes.services.recept_proef import (
    bewaar_proef,
    gooi_proef_weg,
    maak_proef,
    versie_in_gebruik,
    versies_overzicht,
)
from recipes.services.recept_versie import bouw_snapshot
from recipes.services.recipe_create import ComponentInput, IngredientInput
from recipes.tests.test_services_recept_versie import VersieBasis


class ProefTests(VersieBasis):
    def _structuur(self, water: str) -> dict[str, object]:
        return {
            "name": "V-brood",
            "input_mode": "gram",
            "ingredient_inputs": [
                IngredientInput("V-bloem", Decimal("100"), Decimal("3800"), "gram", True),
                IngredientInput(
                    "V-water", Decimal(water), Decimal("2660"), "gram", display_order=1
                ),
            ],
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

    def test_proef_krijgt_volgend_nummer_en_de_snapshot_van_de_versie_in_gebruik(self) -> None:
        proef = maak_proef(self.brood, "meer water")
        v1 = versie_in_gebruik(self.brood)

        self.assertEqual((v1.nummer, proef.nummer, proef.status), (1, 2, RecipeVersionStatus.PROEF))
        self.assertEqual(proef.basis, v1)
        self.assertEqual(proef.snapshot, v1.snapshot)

    def test_proef_opslaan_raakt_het_live_recept_niet(self) -> None:
        live = bouw_snapshot(self.brood)
        proef = maak_proef(self.brood, "meer water")

        bewaar_proef(proef, self._structuur("72"))

        self.assertEqual(bouw_snapshot(self.brood), live)
        water = [r for r in proef.snapshot["regels"] if r["naam"] == "V-water"][0]
        self.assertEqual(water["percentage"], "72.00")
        self.assertIn("V-water", [w["naam"] for w in proef.wijzigingen])

    def test_elke_opslag_bewaart_de_vorige_stand(self) -> None:
        proef = maak_proef(self.brood, "meer water")
        bewaar_proef(proef, self._structuur("72"))
        bewaar_proef(proef, self._structuur("74"))

        self.assertEqual(len(proef.tussenstanden), 2)
        vorige = [
            r for r in proef.tussenstanden[-1]["snapshot"]["regels"] if r["naam"] == "V-water"
        ][0]
        self.assertEqual(vorige["percentage"], "72.00")

    def test_meerdere_proeven_tegelijk(self) -> None:
        a = maak_proef(self.brood, "meer water")
        b = maak_proef(self.brood, "meer desem")
        self.assertEqual((a.nummer, b.nummer), (2, 3))

    def test_weggooien_verwijdert_niet_en_daarna_niet_meer_opslaan(self) -> None:
        proef = maak_proef(self.brood, "weg")
        gooi_proef_weg(proef)
        proef.refresh_from_db()
        self.assertEqual(proef.status, RecipeVersionStatus.WEGGEGOOID)
        with self.assertRaises(ValidationError):
            bewaar_proef(proef, self._structuur("72"))

    def test_proef_maakt_geen_nieuw_subrecept(self) -> None:
        proef = maak_proef(self.brood, "kind")
        with self.assertRaises(ValidationError):
            bewaar_proef(proef, self._structuur("72") | {"nieuw_subrecept": True})

    def test_naam_verplicht_en_basis_moet_van_dit_recept_zijn(self) -> None:
        with self.assertRaises(ValidationError):
            maak_proef(self.brood, "  ")
        ander = Recipe.objects.create(
            tenant=self.tenant, name="V-ander", final_weight=Decimal("500")
        )
        with self.assertRaises(ValidationError):
            maak_proef(self.brood, "x", basis=versie_in_gebruik(ander))

    def test_overzicht_nieuwste_eerst_zonder_weggegooide(self) -> None:
        a = maak_proef(self.brood, "meer water")
        b = maak_proef(self.brood, "weg")
        gooi_proef_weg(b)

        overzicht = versies_overzicht(self.brood)

        self.assertEqual(
            [(v["nummer"], v["status"]) for v in overzicht],
            [(a.nummer, "proef"), (1, "in_gebruik")],
        )
        self.assertEqual(overzicht[0]["basis_nummer"], 1)
        self.assertNotIn("snapshot", overzicht[0])
