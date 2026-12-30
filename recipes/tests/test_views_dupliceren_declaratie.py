"""Product dupliceren en de declaratie (hertest f773babbb, L2; 10 dec 2026).

Een kopie gedraagt zich voor de declaratie precies als het origineel (besluiten de productowner 10 dec,
"1a2a"): een tekst die MadeFlow schreef, volgt het recept ook op de kopie; een eigen tekst blijft
staan, met de waarschuwing en de aparte allergenenlijst. Via de echte dupliceer-view en de echte
receptopslag.
"""

from __future__ import annotations

from typing import Any

from rest_framework.test import APIClient

from products.models import Product
from recipes.models import Ingredient
from recipes.services.sync_products import _build_ingredients_text
from recipes.tests import test_views_declaratie_volgt_recept as volgt
from recipes.tests.test_views_declaratie_volgt_recept import EIGEN


class DupliceerDeclaratieTests(volgt.DeclaratieNaReceptopslagTests):
    # Alleen de tests hieronder; de geërfde draaien al in hun eigen module.
    test_2a_water_naar_appelsap_volgt_zonder_nieuw_allergeen = None  # type: ignore[assignment]
    test_1a_eigen_tekst_mist_melk_waarschuwing_op_product_en_recept = None  # type: ignore[assignment]
    test_1a_waarschuwing_weg_na_eigen_tekst_aanpassen_of_sync = None  # type: ignore[assignment]

    def _dupliceer(self, product: Product, **opties: Any) -> Product:
        api = APIClient()
        api.force_authenticate(user=self.user)
        r = api.post(
            f"/api/products/manage/{product.pk}/duplicate/",
            {"copy_recipe": True, **opties},
            format="json",
        )
        self.assertEqual(r.status_code, 201, r.content)
        return Product.objects.get(pk=r.json()["id"])

    def test_kopie_van_gevolgde_tekst_volgt_water_naar_melk(self) -> None:
        kopie = self._dupliceer(self.gevolgd)
        melk = Ingredient.objects.create(tenant=self.tenant, name="D-Melk", allergens=["milk"])
        self._wissel(melk)
        kopie.refresh_from_db()
        self.assertEqual(kopie.ingredients_text, _build_ingredients_text(self.recept))
        self.assertIn("d-melk", kopie.ingredients_text.lower())
        self.assertEqual(kopie.ingredients_text, self.gevolgd.ingredients_text)
        self.assertEqual(kopie.recipe_ingredients_text, kopie.ingredients_text)
        self.assertIn("milk", kopie.allergens)
        self.assertEqual(self._product_api(kopie)["declaratie_mist"], [])

    def test_kopie_van_eigen_tekst_blijft_staan_met_waarschuwing(self) -> None:
        kopie = self._dupliceer(self.eigen)
        melk = Ingredient.objects.create(tenant=self.tenant, name="D-Melk", allergens=["milk"])
        self._wissel(melk)
        kopie.refresh_from_db()
        self.assertEqual(kopie.ingredients_text, EIGEN)
        self.assertIn("milk", kopie.allergens)
        self.assertEqual(self._product_api(kopie)["declaratie_mist"], ["milk"])
        self.assertEqual(
            self._product_api(kopie)["declaratie_mist"],
            self._product_api(self.eigen)["declaratie_mist"],
        )

    def test_openstaande_waarschuwing_gaat_mee(self) -> None:
        melk = Ingredient.objects.create(tenant=self.tenant, name="D-Melk", allergens=["milk"])
        self._wissel(melk)
        self.assertEqual(self._product_api(self.eigen)["declaratie_mist"], ["milk"])
        kopie = self._dupliceer(self.eigen)
        self.assertEqual(kopie.allergenen_buiten_tekst, ["milk"])
        self.assertEqual(self._product_api(kopie)["declaratie_mist"], ["milk"])

    def test_kopie_zonder_recept_neemt_geen_receptdeclaratie_mee(self) -> None:
        kopie = self._dupliceer(self.gevolgd, copy_recipe=False)
        self.gevolgd.refresh_from_db()
        self.assertIsNone(kopie.recipe_id)
        self.assertEqual(kopie.ingredients_text, self.gevolgd.ingredients_text)
        self.assertIsNone(kopie.recipe_ingredients_text)

    def test_kopie_met_recept_houdt_voeding_en_sync(self) -> None:
        """De productowner 10 dec, "1a": geen "Sync nu" op de kopie en de voeding staat in de webshop."""
        from decimal import Decimal

        from products.models import PriceCategory, ProductCategory, ProductPrice

        Product.objects.filter(pk=self.gevolgd.pk).update(
            energy_kj=Decimal("1100"), salt=Decimal("1.2"), is_active=True
        )
        self.gevolgd.refresh_from_db()
        winkel_cat = ProductCategory.objects.create(
            tenant=self.tenant, name="D-brood", slug="d-brood", show_in_webshop=True
        )
        self.gevolgd.categories.add(winkel_cat)
        ProductPrice.objects.create(
            product=self.gevolgd,
            category=PriceCategory.objects.get(tenant=self.tenant, slug="retail"),
            price=Decimal("4.00"),
        )
        self.assertFalse(self._product_api(self.gevolgd)["is_recipe_stale"])
        kopie = self._dupliceer(self.gevolgd, name="D-kopie")
        self.assertEqual(kopie.recipe_synced_at, self.gevolgd.recipe_synced_at)
        self.assertFalse(self._product_api(kopie)["is_recipe_stale"])
        Product.objects.filter(pk=kopie.pk).update(is_active=True)
        winkel = APIClient().get("/api/products/")
        self.assertEqual(winkel.status_code, 200, winkel.content[:300])
        data = next(p for p in winkel.json() if p["name"] == "D-kopie")
        self.assertTrue(data["voeding_uit_recept"])
        self.assertEqual(Decimal(str(data["energy_kj"])), Decimal("1100"))
        self.assertEqual(Decimal(str(data["salt"])), Decimal("1.2"))

    def test_kopie_zonder_recept_houdt_voeding_en_nevo_bronregel(self) -> None:
        from decimal import Decimal

        from django.utils import timezone

        from products.models import PriceCategory, ProductCategory, ProductPrice

        Product.objects.filter(pk=self.gevolgd.pk).update(
            energy_kj=Decimal("1100"), recipe_synced_at=timezone.now()
        )
        self.gevolgd.refresh_from_db()
        winkel_cat = ProductCategory.objects.create(
            tenant=self.tenant, name="Z-brood", slug="z-brood", show_in_webshop=True
        )
        self.gevolgd.categories.add(winkel_cat)
        ProductPrice.objects.create(
            product=self.gevolgd,
            category=PriceCategory.objects.get(tenant=self.tenant, slug="retail"),
            price=Decimal("4.00"),
        )
        kopie = self._dupliceer(self.gevolgd, copy_recipe=False, name="Z-kopie")
        kopie.refresh_from_db()
        self.assertEqual(kopie.energy_kj, Decimal("1100"))
        self.assertIsNone(kopie.recipe_id)
        self.assertIsNotNone(kopie.recipe_synced_at)
        self.assertFalse(self._product_api(kopie)["is_recipe_stale"])
        Product.objects.filter(pk=kopie.pk).update(is_active=True)
        winkel = APIClient().get("/api/products/")
        data = next(p for p in winkel.json() if p["name"] == "Z-kopie")
        self.assertTrue(data["voeding_uit_recept"])
