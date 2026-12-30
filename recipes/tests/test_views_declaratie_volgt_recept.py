"""Declaratie na een receptopslag, via het echte opslaan-endpoint (fixronde E, 10 dec 2026).

- 2a: een door MadeFlow geschreven declaratie volgt het recept bij elke receptopslag, ook zonder
  nieuw allergeen (water -> appelsap).
- 1a: mist een eigen tekst een nieuw allergeen, dan waarschuwt de backoffice (product en recept);
  de tekst zelf blijft staan.
"""

from __future__ import annotations

from typing import Any

from rest_framework.test import APIClient

from products.models import Product
from recipes.models import Ingredient
from recipes.services.rekenblad import rekenblad
from recipes.services.sync_products import (
    _build_ingredients_text,
    echte_achterstand,
    sync_recipe_to_products,
)
from recipes.tests import test_recept_getypt_endpoints as endpoints
from recipes.tests.harnas.typen import eigen_regels
from recipes.tests.test_services_recept_getypt import _w

EIGEN = "Mijn eigen tekst, met liefde."


class DeclaratieNaReceptopslagTests(endpoints.ReceptGetyptEndpointTests):
    # Alleen de tests hieronder; de geërfde endpointtests draaien al in hun eigen module.
    test_voorbeeld_en_opslaan_rondgang = None  # type: ignore[assignment]
    test_opslaan_meldt_de_producten_van_recepten_die_het_genest_gebruiken = None  # type: ignore[assignment]
    test_wissel_naar_melk_zet_melk_in_de_declaratie_die_madeflow_schreef = None  # type: ignore[assignment]
    test_misbruik = None  # type: ignore[assignment]
    test_opslaan_leeg_en_verouderd = None  # type: ignore[assignment]
    test_proef_met_wijzigingen_zonder_versies_niet_gevonden = None  # type: ignore[assignment]
    test_query_telling_niet_hoger_dan_de_oude_invoer = None  # type: ignore[assignment]

    def setUp(self) -> None:
        super().setUp()
        self.gevolgd = Product.objects.create(
            tenant=self.tenant, name="E gevolgd", recipe=self.recept
        )
        self.eigen = Product.objects.create(tenant=self.tenant, name="E eigen", recipe=self.recept)
        sync_recipe_to_products(self.recept)
        Product.objects.filter(pk=self.eigen.pk).update(ingredients_text=EIGEN)

    def _wissel(self, naar: Ingredient, van: str = "Water") -> None:
        self.recept.refresh_from_db()
        regels = [
            r["regel_id"]
            for r in eigen_regels(rekenblad(self.recept), self.recept)
            if r["naam"] == van
        ]
        self.assertTrue(regels)
        body = {
            "wijzigingen": [_w("wissel", w, None, "", ingredient=naar.pk) for w in regels],
            "loaded_updated_at": self.recept.updated_at.isoformat(),
        }
        antwoord = self._opslaan(self.recept.pk, body)
        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        self.gevolgd.refresh_from_db()
        self.eigen.refresh_from_db()

    def _product_api(self, product: Product) -> dict[str, Any]:
        api = APIClient()
        api.force_authenticate(user=self.user)
        r = api.get(f"/api/products/manage/{product.pk}/")
        self.assertEqual(r.status_code, 200, r.content)
        data: dict[str, Any] = r.json()
        return data

    def test_2a_water_naar_appelsap_volgt_zonder_nieuw_allergeen(self) -> None:
        appelsap = Ingredient.objects.create(tenant=self.tenant, name="E-Appelsap")
        self._wissel(appelsap)
        self.assertIn("e-appelsap", self.gevolgd.ingredients_text.lower())
        self.assertEqual(self.gevolgd.ingredients_text, _build_ingredients_text(self.recept))
        self.assertEqual(self.gevolgd.recipe_ingredients_text, self.gevolgd.ingredients_text)
        self.assertEqual(self.eigen.ingredients_text, EIGEN)
        self.assertEqual(self._product_api(self.eigen)["declaratie_mist"], [])

    def test_1a_eigen_tekst_mist_melk_waarschuwing_op_product_en_recept(self) -> None:
        melk = Ingredient.objects.create(tenant=self.tenant, name="E-Melk", allergens=["milk"])
        self._wissel(melk)
        self.assertEqual(self.eigen.ingredients_text, EIGEN)
        self.assertIn("milk", self.eigen.allergens)
        self.assertEqual(self._product_api(self.eigen)["declaratie_mist"], ["milk"])
        # Een tekst die het recept volgt, heeft melk al in de tekst: geen waarschuwing.
        self.assertEqual(self._product_api(self.gevolgd)["declaratie_mist"], [])
        detail = self.client.get(f"/recipes/api/recipes/{self.recept.pk}/").json()
        self.assertEqual(
            detail["declaratie_mist"],
            [{"id": self.eigen.pk, "naam": "E eigen", "allergenen": ["Melk"]}],
        )

    def test_1a_waarschuwing_weg_na_eigen_tekst_aanpassen_of_sync(self) -> None:
        melk = Ingredient.objects.create(tenant=self.tenant, name="E-Melk", allergens=["milk"])
        self._wissel(melk)
        api = APIClient()
        api.force_authenticate(user=self.user)
        r = api.patch(
            f"/api/products/manage/{self.eigen.pk}/",
            {"ingredients_text": EIGEN + " Bevat: MELK."},
            format="json",
        )
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self._product_api(self.eigen)["declaratie_mist"], [])

        sesam = Ingredient.objects.create(tenant=self.tenant, name="E-Sesam", allergens=["sesame"])
        self._wissel(sesam, van="E-Melk")
        self.assertEqual(self._product_api(self.eigen)["declaratie_mist"], ["sesame"])
        sync_recipe_to_products(self.recept)
        self.assertEqual(self._product_api(self.eigen)["declaratie_mist"], [])

    def _sync_een_uur_eerder(self) -> None:
        """De klok staat in deze tests stil: de laatste sync een uur terug, dan is het recept
        daarna gewijzigd (de tijdregel van ``is_recipe_stale``)."""
        from datetime import timedelta

        self.recept.refresh_from_db()
        Product.objects.filter(recipe=self.recept).update(
            recipe_synced_at=self.recept.updated_at - timedelta(hours=1)
        )

    def test_syncbalk_weg_als_tekst_en_allergenen_al_gevolgd_zijn(self) -> None:
        """Bakkersproef f87a5ff34 (10 dec 2026, oranje 5): na water -> melk stonden tekst en
        allergenen al op het product, maar de balk "recept gewijzigd sinds de laatste sync" bleef.
        """
        self._sync_een_uur_eerder()
        melk = Ingredient.objects.create(tenant=self.tenant, name="E-Melk", allergens=["milk"])
        self._wissel(melk)
        self.assertFalse(self._product_api(self.gevolgd)["is_recipe_stale"])
        self.assertFalse(echte_achterstand(self.gevolgd))
        # Een eigen tekst blijft staan (1a): die telt niet als achterstand.
        self.assertFalse(self._product_api(self.eigen)["is_recipe_stale"])

    def test_syncbalk_blijft_als_er_een_allergeen_af_moet(self) -> None:
        """Een allergeen eraf gaat niet vanzelf (alleen erbij is veilig): dan wel de balk."""
        self._sync_een_uur_eerder()
        melk = Ingredient.objects.create(tenant=self.tenant, name="E-Melk", allergens=["milk"])
        self._wissel(melk)
        appelsap = Ingredient.objects.create(tenant=self.tenant, name="E-Appelsap")
        self._wissel(appelsap, van="E-Melk")
        self.assertIn("milk", self.gevolgd.allergens)
        self.assertTrue(self._product_api(self.gevolgd)["is_recipe_stale"])
        self.assertTrue(echte_achterstand(self.gevolgd))
