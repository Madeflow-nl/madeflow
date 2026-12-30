"""Besluit productowner 9 dec (1a, 5a vervalt): per stuk volgt het aantal stuks uit het product.

Werkvel en planning rekenen een recept per stuk op het gewicht van het product (R8b1, ``bereken``):
het deeg is besteld x gewicht x verlies, dus uit één batch gaan deeg / (gewicht x verlies) stuks.
Het ``default_quantity`` van het recept telt daar niet in mee: een bestaand recept met een ander
getal in de db rekent hetzelfde.
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from products.models import Product
from recipes.models import Recipe
from recipes.services.calc.bereken import Bestelling, bereken
from recipes.services.rekenblad import rekenblad


class AantalUitHetProductTests(MadeFlowTestCase):
    def _recept(self, aantal: int) -> Recipe:
        from recipes.serializers import RecipeCreateSerializer
        from recipes.services.recept_aanmaken import maak_recept

        data = RecipeCreateSerializer(
            data={
                "name": f"Bolletjesdeeg {aantal}",
                "input_mode": "gram",
                "default_quantity": aantal,
                "production_loss": "12",
                "bake_loss": "0",
                "batch_invoer": False,
                "ingredients": [
                    {"ingredient_name": "Tarwebloem", "amount_grams": "1000", "is_flour": True},
                    {"ingredient_name": "Water", "amount_grams": "600"},
                    {"ingredient_name": "Boter", "amount_grams": "80"},
                ],
            }
        )
        assert data.is_valid(), data.errors
        return maak_recept(self.tenant, dict(data.validated_data))

    def _product(self, recept: Recipe) -> Product:
        return Product.objects.create(
            tenant=self.tenant,
            name=f"Bolletje {recept.pk}",
            sku=f"AUP-{recept.pk}",
            vat_category=self.vat_laag,
            recipe=recept,
            weight_grams=75,
        )

    def test_deeg_gedeeld_door_gewicht_maal_verlies(self) -> None:
        recept = self._recept(1)
        product = self._product(recept)
        self.assertEqual(recept.batch_g, Decimal("1680"))
        # 75 / 0,88 = 85,23 g afwegen; 1.680 / 85,23 = 19,7 -> 19 stuks uit één batch (het blok).
        regel = next(p for p in rekenblad(recept)["producten"] if p["id"] == product.pk)
        self.assertEqual((regel["uit_batch"], regel["afwegen"]), (19, 85.23))
        # Het werkvel: 20 besteld is 20 x 75 / 0,88 = 1.704,5 g, 10 besteld de helft (852,3 g).
        self.assertEqual(
            bereken(recept, Bestelling(product, 20)).total_dough_weight.quantize(Decimal("1")),
            Decimal("1705"),
        )
        self.assertEqual(
            bereken(recept, Bestelling(product, 10)).total_dough_weight.quantize(Decimal("1")),
            Decimal("852"),
        )

    def test_een_bestaand_aantal_op_het_recept_verandert_niets(self) -> None:
        een, twintig = self._recept(1), self._recept(20)
        self.assertEqual((een.default_quantity, twintig.default_quantity), (1, 20))
        uit = []
        for recept in (een, twintig):
            product = self._product(recept)
            regel = next(p for p in rekenblad(recept)["producten"] if p["id"] == product.pk)
            uitkomst = bereken(recept, Bestelling(product, 7))
            uit.append((regel["uit_batch"], regel["afwegen"], uitkomst.total_dough_weight))
        self.assertEqual(uit[0], uit[1])
