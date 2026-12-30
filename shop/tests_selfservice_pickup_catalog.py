"""Tests voor de ophaalpunt-catalogus (GET /ophaalpunt/producten/).

De catalogus is de webshop-catalogus minus de categorieen met
``hide_products_from_ophaalpunt``. Borgt: opt-in-404, de geweerde categorie
valt weg, de rest blijft, en de webshop zelf verandert niet.
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import TwoTenantTestCase
from products.models import Product, ProductCategory, ProductPrice

_CATALOG_URL = "/ophaalpunt/producten/"


class SelfServicePickupCatalogTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.brood = self._product("Desem")
        koffie = ProductCategory.objects.create(
            tenant=self.tenant, name="Koffie", hide_products_from_ophaalpunt=True
        )
        self.koffie = self._product("Colombia")
        self.koffie.categories.add(koffie)

    def _product(self, name: str) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=name, is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("3.00")
        )
        return product

    def _enable(self) -> None:
        self.tenant.selfservice_pickup_enabled = True
        self.tenant.save(update_fields=["selfservice_pickup_enabled"])

    def _ids(self, url: str) -> set[int]:
        resp = self.client.get(url, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        rows = data["products"] if isinstance(data, dict) else data
        return {row["id"] for row in rows}

    def test_optin_uit_404(self) -> None:
        resp = self.client.get(_CATALOG_URL, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(resp.status_code, 404)

    def test_geweerde_categorie_valt_weg(self) -> None:
        self._enable()
        ids = self._ids(_CATALOG_URL)
        self.assertIn(self.brood.pk, ids)
        self.assertNotIn(self.koffie.pk, ids)

    def test_webshop_catalogus_houdt_de_categorie(self) -> None:
        self._enable()
        ids = self._ids("/api/products/")
        self.assertIn(self.brood.pk, ids)
        self.assertIn(self.koffie.pk, ids)

    def test_categorie_alleen_ophaalpunt_staat_er_wel(self) -> None:
        """Webshop uit, Ophaalpunt aan: op het ophaalpunt wel, in de webshop niet
        (vlaggen los, besluit 1 okt 2026; derde koude blik)."""
        self._enable()
        balie = ProductCategory.objects.create(
            tenant=self.tenant, name="Balie", hide_products_from_webshop=True
        )
        taart = self._product("Taart")
        taart.categories.add(balie)
        self.assertIn(taart.pk, self._ids(_CATALOG_URL))
        self.assertNotIn(taart.pk, self._ids("/api/products/"))

    def test_product_alleen_kassa_blijft_weg(self) -> None:
        """Het product-vinkje 'alleen aan de kassa' sluit het ophaalpunt wel uit."""
        self._enable()
        koffie = self._product("Kop koffie")
        Product.objects.filter(pk=koffie.pk).update(hide_from_webshop=True)
        self.assertNotIn(koffie.pk, self._ids(_CATALOG_URL))
