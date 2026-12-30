"""Gewicht per stuk in een nieuwe proef: het voorbeeld rekent er al mee (sessie Film, 7 dec 2026).

Op test, variant 937 "Desembrood met rozijnen" (basisdeeg 920 g, extra 150 g rozijnen, 930 g
gebakken): Proef, "Hoe zwaar is één stuk?", 930 → 1000 g. De rij toonde 1000 g, maar afwegen bleef
1070 g: het voorbeeld van een proef die nog niet was opgeslagen ging langs de live-route, en die
kende ``producten`` niet. Nu rekent het voorbeeld met dezelfde ``zet_producten_in_proef`` als
proef opslaan.

De som (geen tweede rekenweg, de motor van productie): afwegen = 1000 g / 0,85 = 1176,47 g (verlies
is een percentage van het deeg, sinds 10 dec 2026). De variant rekent per stuk met het basisdeeg
als rest; de extra is een percentage van de bloem, dus alles schuift naar rato mee: rozijnen
1176,47 x 150 / 1070 = 164,9 g, basisdeeg 1011,5 g.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from products.models import Product
from recipes.models import Recipe
from recipes.services.recipe_calc import calculate
from recipes.services.recipe_create import ComponentInput
from recipes.tests.test_services_variantgewicht import _VariantBasis


class NieuweProefGewichtTests(_VariantBasis):
    def setUp(self) -> None:
        super().setUp()
        from recipes.services.recept_proef import versie_in_gebruik

        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        # 30% van de bloem (500 g) = 150 g erbij, zoals de rozijnen van 937.
        variant = self._variant(noten=False)
        self.variant = self._sla_op(variant, [self._extra()])
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Broodje aap met noten",
            sku="VAR-NOOT",
            vat_category=self.vat_laag,
            recipe=self.variant,
            weight_grams=930,
        )
        versie_in_gebruik(self.variant)

    def _extra(self) -> Any:
        from recipes.services.recipe_create import IngredientInput

        return IngredientInput(
            ingredient_name="Walnoot", percentage=Decimal("30"), input_mode="pct", display_order=1
        )

    def _voorbeeld(self, body: dict[str, Any]) -> Any:
        return self.client.post(
            f"/recipes/api/recipes/{self.variant.pk}/rekenblad/voorbeeld/",
            data=json.dumps(body),
            content_type="application/json",
        )

    def _rij(self, blad: dict[str, Any]) -> dict[str, Any]:
        return next(r for r in blad["producten"] if r["id"] == self.product.pk)

    def test_uitgangspunt_is_937(self) -> None:
        # 930,44: de basisbatch is 800 / 0,85 = 941,18 g (op 0,01 g); sinds verlies een percentage
        # van het deeg is (10 dec 2026) is de factor geen eindig getal meer (was 920 g exact).
        self.assertEqual(self.variant.final_weight, Decimal("930.44"))
        blad = self.client.get(f"/recipes/api/recipes/{self.variant.pk}/rekenblad/").json()
        self.assertAlmostEqual(self._rij(blad)["afwegen"], 1094.12, delta=0.1)  # 930 / 0,85

    def test_getypt_gewicht_rekent_door_in_het_voorbeeld(self) -> None:
        body = {
            # Zoals het scherm het stuurt: de productie onveranderd (R16e: zonder stuksgewicht),
            # het getypte gewicht erbij.
            "productie": {"default_quantity": self.variant.default_quantity},
            "producten": [{"product_id": self.product.pk, "weight_grams": 1000}],
        }
        r = self._voorbeeld(body)
        self.assertEqual(r.status_code, 200, r.content)
        rij = self._rij(r.json())
        self.assertEqual(rij["gewicht"], 1000.0)
        self.assertAlmostEqual(rij["afwegen"], 1176.47, delta=0.1)  # 1000 / 0,85
        self.assertEqual(rij["in_gebruik"]["weight_grams"], 930)
        # Niets opgeslagen: live blijft 930 g en het recept ook.
        self.product.refresh_from_db()
        self.variant.refresh_from_db()
        self.assertEqual(self.product.weight_grams, 930)
        self.assertEqual(self.variant.final_weight, Decimal("930.44"))

    def test_productie_rekent_naar_rato_met_hetzelfde_gewicht(self) -> None:
        """De som achter het scherm: één stuk van 1000 g, zoals productie het afweegt."""
        uit = calculate(self.variant, 1, Decimal("1000"), Decimal("15"), Decimal("0"))
        noten = sum(
            (
                i.grams
                for c in uit.components
                for i in c.ingredients
                if i.ingredient_id == self.noot.id
            ),
            Decimal("0"),
        )
        deeg = 1000 / 0.85
        self.assertAlmostEqual(float(uit.total_dough_weight), deeg, delta=0.5)
        self.assertAlmostEqual(float(noten), deeg * 150 / 1070, delta=0.5)
        self.assertAlmostEqual(float(uit.total_dough_weight - noten), deeg * 920 / 1070, delta=0.5)

    def test_opslaan_van_de_nieuwe_proef_bewaart_wat_het_voorbeeld_toonde(self) -> None:
        from recipes.services.recept_proef import bewaar_proef, maak_proef
        from recipes.services.rekenblad_voorbeeld import rekenblad_van_versie

        producten = [{"product_id": self.product.pk, "weight_grams": 1000}]
        voorbeeld = self._voorbeeld({"producten": producten}).json()
        proef = maak_proef(self.variant, "zwaarder brood")
        structuur = {
            "name": self.variant.name,
            "ingredient_inputs": [self._extra()],
            "component_inputs": [
                ComponentInput(child_recipe_id=self.basis.id, role="basisdeeg"),
            ],
            "input_mode": "gram",
        }
        bewaar_proef(proef, structuur, {}, producten=producten)
        opgeslagen = rekenblad_van_versie(proef)
        self.assertEqual(self._rij(opgeslagen)["gewicht"], self._rij(voorbeeld)["gewicht"])
        self.assertEqual(self._rij(opgeslagen)["afwegen"], self._rij(voorbeeld)["afwegen"])
        self.product.refresh_from_db()
        self.assertEqual(self.product.weight_grams, 930)

    def test_zonder_receptversies_telt_het_getypte_gewicht_niet(self) -> None:
        self.tenant.receptversies_aan = False
        self.tenant.save(update_fields=["receptversies_aan"])
        r = self._voorbeeld({"producten": [{"product_id": self.product.pk, "weight_grams": 1000}]})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self._rij(r.json())["gewicht"], 930.0)

    def test_fout_gewicht_en_vreemd_product_geven_een_nette_weigering(self) -> None:
        r = self._voorbeeld({"producten": [{"product_id": self.product.pk, "weight_grams": 0}]})
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn("error", r.json())
        r = self._voorbeeld({"producten": [{"product_id": 999999, "weight_grams": 1000}]})
        self.assertEqual(r.status_code, 400, r.content)
        self.assertEqual(Recipe.objects.get(pk=self.variant.pk).final_weight, Decimal("930.44"))
