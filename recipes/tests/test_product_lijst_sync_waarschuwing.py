"""De ⚠ in de productlijst volgt dezelfde "echte achterstand" als het productscherm (poort
d21ce270d, laag 2; 10 dec 2026): een recept dat na de sync alleen een tijdstempel kreeg, zet geen
⚠ als "Sync nu" niets zou veranderen."""

from __future__ import annotations

from typing import Any

from django.utils import timezone
from rest_framework.test import APIClient

from products.models import Product
from recipes.models import Ingredient, Recipe
from recipes.tests.test_views_declaratie_volgt_recept import DeclaratieNaReceptopslagTests


class ProductLijstSyncWaarschuwingTests(DeclaratieNaReceptopslagTests):
    # Alleen de tests hieronder; de geërfde draaien al in hun eigen module.
    test_2a_water_naar_appelsap_volgt_zonder_nieuw_allergeen = None  # type: ignore[assignment]
    test_1a_eigen_tekst_mist_melk_waarschuwing_op_product_en_recept = None  # type: ignore[assignment]
    test_1a_waarschuwing_weg_na_eigen_tekst_aanpassen_of_sync = None  # type: ignore[assignment]

    def _lijst_stale(self, product: Product) -> bool:
        api = APIClient()
        api.force_authenticate(user=self.user)
        r = api.get("/api/products/manage/", {"page_size": 200})
        self.assertEqual(r.status_code, 200, r.content)
        data: Any = r.json()
        rijen = data["results"] if isinstance(data, dict) else data
        rij = next(p for p in rijen if p["id"] == product.pk)
        return bool(rij["is_recipe_stale"])

    def test_alleen_een_nieuwere_tijdstempel_geeft_geen_waarschuwing(self) -> None:
        Recipe.objects.filter(pk=self.recept.pk).update(updated_at=timezone.now())
        self.gevolgd.refresh_from_db()
        self.assertTrue(self.gevolgd.is_recipe_stale)  # de tijdregel zegt ja
        self.assertFalse(self.gevolgd.echte_sync_achterstand)  # het scherm zegt nee
        self.assertFalse(self._product_api(self.gevolgd)["is_recipe_stale"])
        self.assertFalse(self._lijst_stale(self.gevolgd))

    def test_echte_achterstand_geeft_in_lijst_en_scherm_een_waarschuwing(self) -> None:
        melk = Ingredient.objects.create(tenant=self.tenant, name="E-Melk", allergens=["milk"])
        self._wissel(melk)
        Product.objects.filter(pk=self.gevolgd.pk).update(allergens=[])
        Recipe.objects.filter(pk=self.recept.pk).update(updated_at=timezone.now())
        self.gevolgd.refresh_from_db()
        self.assertTrue(self.gevolgd.echte_sync_achterstand)
        self.assertTrue(self._product_api(self.gevolgd)["is_recipe_stale"])
        self.assertTrue(self._lijst_stale(self.gevolgd))
