"""Het aanmaak-endpoint bewaart de meegestuurde batchgrootte.

Bakkerstest 5 dec 2026: het scherm stuurde bij een nieuw recept geen batchgrootte, zodat
een getypte batch van 42 stuks na aanmaken op 1 stond.
"""

from __future__ import annotations

import json
from typing import Any

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe

URL = "/recipes/api/recipes/create/"


class CreateBatchgrootteTests(MadeFlowTestCase):
    def _payload(self, **extra: Any) -> dict[str, Any]:
        return {
            "name": "Frans brood",
            "input_mode": "gram",
            "ingredients": [
                {
                    "ingredient_name": "Tarwebloem",
                    "amount_grams": "6700",
                    "percentage": "100",
                    "is_flour": True,
                },
                {"ingredient_name": "Water / H2O", "amount_grams": "4489", "percentage": "67"},
            ],
            "components": [],
            **extra,
        }

    def _post(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        resp = self.client.post(URL, data=json.dumps(body), content_type="application/json")
        return resp.status_code, resp.json()

    def test_batchgrootte_wordt_bewaard(self) -> None:
        status, data = self._post(self._payload(default_quantity=42))
        self.assertEqual(status, 201, data)
        self.assertEqual(Recipe.objects.get(pk=data["id"]).default_quantity, 42)

    def test_zonder_batchgrootte_blijft_het_1(self) -> None:
        status, data = self._post(self._payload())
        self.assertEqual(status, 201, data)
        self.assertEqual(Recipe.objects.get(pk=data["id"]).default_quantity, 1)

    def test_batchgrootte_nul_wordt_geweigerd(self) -> None:
        status, _ = self._post(self._payload(default_quantity=0))
        self.assertEqual(status, 400)

    # --- Bakkersproef 5 dec 2026: getypt 5000 en 3000 g werd na opslaan 6469 en 3881 g ---

    def test_getypte_grammen_zonder_stuksgewicht_worden_de_batch(self) -> None:
        """Zonder stuksgewicht schaalde het scherm naar aantal x 750 g x verlies. De getypte
        grammen zijn dan de batch: het recept krijgt ze als batchgewicht en toont wat er getypt is.
        """
        from decimal import Decimal

        body = self._payload(default_quantity=12)
        status, data = self._post(body)
        self.assertEqual(status, 201, data)
        recept = Recipe.objects.get(pk=data["id"])
        # P1 (R11a): per regel alleen het %, de batch is de som van de getypte grammen.
        self.assertEqual(
            list(recept.recipe_ingredients.values_list("amount_grams", flat=True)), [None, None]
        )
        self.assertEqual(recept.batch_g, Decimal("11189"))
        self.assertTrue(recept.batch_invoer)  # geen kuip meer: per batch (besluit 1a, 5 dec 2026)
        # Het stuksgewicht volgt uit de getypte grammen en het aantal (bakkersproef ronde 2):
        # 12 stuks uit 11.189 g deeg, teruggerekend door het verlies van de bakkerij.
        from recipes.services.recipe_calc import resolve_recipe_loss

        productie, bak = resolve_recipe_loss(recept)
        factor = 1 / ((1 - productie / 100) * (1 - bak / 100))
        assert recept.final_weight is not None
        self.assertAlmostEqual(float(recept.final_weight * 12 * factor), 11189.0, delta=0.2)

    def test_stuksgewicht_400_en_zonder_grammen_blijft_het_per_stuk(self) -> None:
        """R16e: een stuksgewicht bij aanmaken is geen invoer meer (400, niets aangemaakt)."""
        status, data = self._post(self._payload(default_quantity=12, final_weight="350"))
        self.assertEqual(status, 400, data)
        self.assertIn("herlaad", data["error"])
        self.assertFalse(Recipe.objects.filter(name="Frans brood").exists())
        procenten = self._payload(name="Procentbrood", input_mode="pct")
        for regel in procenten["ingredients"]:
            del regel["amount_grams"]
        status, data = self._post(procenten)
        self.assertEqual(status, 201, data)
        self.assertFalse(Recipe.objects.get(pk=data["id"]).batch_invoer)

    def test_bij_een_stuk_is_de_batch_een_stuk(self) -> None:
        """Eén stuk (voordeeg, spijs): per batch, het stuksgewicht is de hele batch na verlies."""
        from decimal import Decimal

        body = self._payload()
        status, data = self._post(body)
        self.assertEqual(status, 201, data)
        recept = Recipe.objects.get(pk=data["id"])
        self.assertTrue(recept.batch_invoer)
        # P1 (R11a): per regel alleen het %, de batch is de som van de getypte grammen.
        self.assertEqual(
            list(recept.recipe_ingredients.values_list("amount_grams", flat=True)), [None, None]
        )
        self.assertEqual(recept.batch_g, Decimal("11189"))
        self.assertIsNotNone(recept.final_weight)


class NieuwPerStukDanKoppelenTests(MadeFlowTestCase):
    """Besluit productowner 9 dec (1a, 5a vervalt): een nieuw recept per stuk is 1 keer de batch; een
    product zonder gewicht dat daarna gekoppeld wordt, krijgt geen gewicht uit het recept."""

    def test_aanmaken_per_stuk_dan_koppelen_zonder_gewicht_leidt_niets_af(self) -> None:
        from products.models import Product
        from recipes.services.productgewicht import bij_koppelen

        # Zoals het scherm aanmaakt: per stuk gekozen, geen aantal (1 keer de batch).
        body = {
            "name": "Bolletjesdeeg",
            "input_mode": "gram",
            "default_quantity": 1,
            "batch_invoer": False,
            "production_loss": "12",
            "bake_loss": "0",
            "ingredients": [
                {"ingredient_name": "Tarwebloem", "amount_grams": "1000", "is_flour": True},
                {"ingredient_name": "Water", "amount_grams": "600"},
                {"ingredient_name": "Boter", "amount_grams": "80"},
            ],
            "components": [],
        }
        resp = self.client.post(URL, data=json.dumps(body), content_type="application/json")
        self.assertEqual(resp.status_code, 201, resp.content)
        recept = Recipe.objects.get(pk=resp.json()["id"])
        self.assertEqual((recept.batch_invoer, recept.default_quantity), (False, 1))
        product = Product.objects.create(
            tenant=self.tenant,
            name="Bolletje",
            sku="NPS-1",
            vat_category=self.vat_laag,
            recipe=recept,
        )
        bij_koppelen(product, actor=self.user)
        product.refresh_from_db()
        self.assertIsNone(product.weight_grams)
