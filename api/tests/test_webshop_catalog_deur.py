"""Catalogus en categorieën volgen ``?deur=`` vóór de deur uit de sessie.

De productkiezer op de accountpagina's (bestelling of vaste bestelling wijzigen)
hoort bij een bestelling, niet bij de deur die de klant eerder in de winkel koos.
Klantmelding 23 nov 2026: na de postdeur stonden brood en zoetwaren niet meer in
de kiezer van een afhaalbestelling.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import override_settings

from core.test_base import MadeFlowTestCase
from products.models import Product, ProductCategory, ProductPrice


@override_settings(ROOT_URLCONF="shop.urls")
class CatalogusDeurTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.brood = self._product("Desembrood", "Brood", niet_per_post=True)
        self.meel = self._product("Tarwebloem", "Meel", niet_per_post=False)

    def _product(self, naam: str, categorie: str, *, niet_per_post: bool) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=naam,
            is_active=True,
            vat_category=self.vat_laag,
            niet_per_post=niet_per_post,
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("4.00")
        )
        cat = ProductCategory.objects.create(
            tenant=self.tenant, name=categorie, slug=categorie.lower()
        )
        product.categories.add(cat)
        return product

    def _kies_deur(self, deur: str) -> None:
        sessie = self.client.session
        sessie["webshop_deur"] = deur
        sessie.save()

    def _producten(self, query: str = "") -> set[str]:
        response = self.client.get(f"/api/products/{query}")
        self.assertEqual(response.status_code, 200)
        return {p["name"] for p in response.json()}

    def _categorieen(self, query: str = "") -> set[str]:
        response = self.client.get(f"/api/categories/{query}")
        self.assertEqual(response.status_code, 200)
        return {c["name"] for c in response.json()["categories"]}

    def test_postdeur_in_sessie_verbergt_brood_in_de_winkel(self) -> None:
        self._kies_deur("post")
        self.assertEqual(self._producten(), {"Tarwebloem"})
        self.assertEqual(self._categorieen(), {"Meel"})

    def test_kiezer_van_afhaalbestelling_toont_brood_ondanks_postdeur(self) -> None:
        self._kies_deur("post")
        self.assertEqual(self._producten("?deur=ophalen"), {"Desembrood", "Tarwebloem"})
        self.assertEqual(self._categorieen("?deur=ophalen"), {"Brood", "Meel"})

    def test_kiezer_van_postbestelling_verbergt_brood_zonder_deur_in_sessie(self) -> None:
        self.assertEqual(self._producten("?deur=post"), {"Tarwebloem"})
        self.assertEqual(self._categorieen("?deur=post"), {"Meel"})

    def test_kiezer_van_postbestelling_verbergt_brood_ondanks_deur_ophalen(self) -> None:
        self._kies_deur("ophalen")
        self.assertEqual(self._producten("?deur=post"), {"Tarwebloem"})

    def test_onbekende_waarde_valt_terug_op_de_sessie(self) -> None:
        self._kies_deur("post")
        self.assertEqual(self._producten("?deur=alles"), {"Tarwebloem"})
        self.assertEqual(self._categorieen("?deur=alles"), {"Meel"})

    def test_zonder_deur_staat_alles_erin(self) -> None:
        self.assertEqual(self._producten(), {"Desembrood", "Tarwebloem"})
