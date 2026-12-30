"""De vraag tussen batch- en productgewicht vóór opslaan (klikproef 10 dec 2026).

``GET /recipes/api/recipes/<id>/gewicht-keuze/``: dezelfde regel als de controle bij opslaan
(``gewicht_keuze_vraag``), zodat het productformulier de vraag toont zodra het verschil ontstaat.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.productgewicht import kies_hele_batches


class GewichtKeuzeApiTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client.force_login(self.user)
        # KG Busbrood: 125 kg deeg, 100 stuks, 15 % verlies = 1062,5 g per brood.
        self.recept = Recipe.objects.create(
            tenant=self.tenant,
            name="KG Busbrood",
            final_weight=Decimal("1062.50"),
            batch_g=Decimal("125000"),
            default_quantity=100,
            batch_invoer=True,
            production_loss=0,
            bake_loss=15,
        )
        bloem = Ingredient.objects.create(tenant=self.tenant, name="Tarwemeel", category="bloem")
        RecipeIngredient.objects.create(
            recipe=self.recept, ingredient=bloem, amount_grams=Decimal("125000"), percentage=100
        )

    def _vraag(self, **params: Any) -> Any:
        return self.client.get(f"/recipes/api/recipes/{self.recept.pk}/gewicht-keuze/", params)

    def test_nieuw_product_van_1000_g_krijgt_de_vraag_bij_koppelen(self) -> None:
        response = self._vraag(gewicht=1000)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["gewicht_keuze"],
            {"gewicht": 1000, "batch_gewicht": 1063, "stuks_voorstel": 106},
        )

    def test_passend_gewicht_of_geen_gewicht_vraagt_niets(self) -> None:
        self.assertIsNone(self._vraag(gewicht=1063).json()["gewicht_keuze"])
        self.assertIsNone(self._vraag().json()["gewicht_keuze"])

    def test_bestaand_product_ongewijzigd_vraagt_niets(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant,
            name="KG Busbrood",
            sku="KG-1",
            vat_category=self.vat_laag,
            recipe=self.recept,
            weight_grams=1000,
            stuks_per_batch=100,
        )
        kies_hele_batches(product)
        self.assertIsNone(
            self._vraag(product=product.pk, gewicht=1000, stuks=100).json()["gewicht_keuze"]
        )
        self.assertEqual(
            self._vraag(product=product.pk, gewicht=1000, stuks=90).json()["gewicht_keuze"][
                "batch_gewicht"
            ],
            1181,
        )

    def test_rommel_geeft_400(self) -> None:
        self.assertEqual(self._vraag(gewicht="abc").status_code, 400)

    def test_ander_bakkerij_geeft_404(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander-gk")
        vreemd = Recipe.objects.create(tenant=ander, name="Vreemd")
        response = self.client.get(f"/recipes/api/recipes/{vreemd.pk}/gewicht-keuze/")
        self.assertEqual(response.status_code, 404)
        vreemd_product = Product.objects.create(
            tenant=ander, name="Vreemd", sku="V-1", vat_category=self.vat_laag
        )
        self.assertEqual(self._vraag(product=vreemd_product.pk).status_code, 404)
