"""Tip van de bakker en herkomst per product via de product-API (docs/features/winkelweergave.md)."""

from __future__ import annotations

from django.core.exceptions import ValidationError

from api.tests._base import ProductAPITestBase, _url
from core.models import Tenant
from products.models import Product, ProductChangeLog, VatCategory

TIP = "Spelt neemt minder water op dan tarwe. Begin met iets minder water."


class ProductTipTests(ProductAPITestBase):
    def setUp(self) -> None:
        super().setUp()
        self.spelt = Product.objects.create(
            tenant=self.tenant, name="Speltbloem", is_active=True, vat_category=self.vat_laag
        )

    def test_opslaan_lezen_en_loggen(self) -> None:
        response = self.api.patch(
            _url(self.spelt.pk), {"tip": f"  {TIP} ", "herkomst": "Noordoostpolder"}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.spelt.refresh_from_db()
        self.assertEqual((self.spelt.tip, self.spelt.herkomst), (TIP, "Noordoostpolder"))
        self.assertEqual(self.api.get(_url(self.spelt.pk)).json()["tip"], TIP)
        log = ProductChangeLog.objects.filter(product=self.spelt).latest("pk")
        self.assertIn("tip", str(log.changes))

    def test_te_lange_tip_geweigerd(self) -> None:
        response = self.api.patch(_url(self.spelt.pk), {"tip": "x" * 281}, format="json")
        self.assertEqual(response.status_code, 400)
        self.spelt.refresh_from_db()
        self.assertEqual(self.spelt.tip, "")

    def test_vangnet_product_clean(self) -> None:
        self.spelt.tip = "x" * 281
        with self.assertRaises(ValidationError) as ctx:
            self.spelt.full_clean()
        self.assertIn("tip", ctx.exception.message_dict)

    def test_product_andere_tenant_niet_te_wijzigen(self) -> None:
        andere = Tenant.objects.create(name="Ander", slug="ander")
        vat = VatCategory.objects.create(tenant=andere, name="Laag", slug="laag", rate="0.09")
        vreemd = Product.objects.create(tenant=andere, name="Vreemd", vat_category=vat)
        response = self.api.patch(_url(vreemd.pk), {"tip": TIP}, format="json")
        self.assertEqual(response.status_code, 404)
        vreemd.refresh_from_db()
        self.assertEqual(vreemd.tip, "")
