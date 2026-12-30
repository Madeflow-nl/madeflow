"""Copy-tenant neemt keuzelijsten, koppelingen en keuzes mee (PLAN_KEUZELIJSTEN COMMIT_13)."""

from __future__ import annotations

from decimal import Decimal

from core.management.commands._copy_tenant_export import export_tenant_content
from core.management.commands._copy_tenant_import import import_tenant_content
from core.test_base import TwoTenantTestCase
from orders.models import Order
from products.models import Keuzelijst, Product, ProductKeuzelijst, ProductOption


class CopyTenantKeuzelijstenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ijs = Product.objects.create(tenant=self.tenant, name="IJs 4 bollen", sku="IJS4")
        self.coupe = Product.objects.create(tenant=self.tenant, name="Coupe", sku="CP")
        self.smaken = Keuzelijst.objects.create(tenant=self.tenant, naam="Smaken A")
        ProductOption.objects.create(lijst=self.smaken, name="Pistache", getal=None)
        ProductOption.objects.create(
            lijst=self.smaken, name="Mango", price_adjustment=Decimal("0.50")
        )
        for product, n in ((self.ijs, 4), (self.coupe, 2)):
            ProductKeuzelijst.objects.create(
                tenant=self.tenant,
                product=product,
                lijst=self.smaken,
                min=n,
                max=n,
                herhaling_mag=True,
            )
        ProductOption.objects.create(product=self.coupe, name="Hoorntje")

    def _kopieer(self) -> None:
        import_tenant_content(export_tenant_content(self.tenant), self.other_tenant)

    def test_lijst_koppelingen_en_keuzes_komen_mee(self) -> None:
        self._kopieer()
        lijst = Keuzelijst.objects.for_tenant(self.other_tenant).get(naam="Smaken A")
        self.assertEqual(sorted(lijst.keuzes.values_list("name", flat=True)), ["Mango", "Pistache"])
        self.assertTrue(lijst.keuzes.filter(product__isnull=True).count() == 2)
        koppelingen = ProductKeuzelijst.objects.for_tenant(self.other_tenant).filter(lijst=lijst)
        self.assertEqual(
            sorted((k.product.sku, k.min, k.max, k.herhaling_mag) for k in koppelingen),
            [("CP", 2, 2, True), ("IJS4", 4, 4, True)],
        )
        coupe = Product.objects.get(tenant=self.other_tenant, sku="CP")
        hoorntje = ProductOption.objects.get(product=coupe, name="Hoorntje")
        self.assertEqual(hoorntje.lijst.tenant_id, self.other_tenant.pk)

    def test_tweede_keer_kopieren_maakt_geen_dubbele(self) -> None:
        self._kopieer()
        self._kopieer()
        self.assertEqual(
            Keuzelijst.objects.for_tenant(self.other_tenant).filter(naam="Smaken A").count(), 1
        )
        self.assertEqual(
            ProductOption.objects.filter(lijst__tenant=self.other_tenant, name="Pistache").count(),
            1,
        )
        self.assertEqual(ProductKeuzelijst.objects.for_tenant(self.other_tenant).count(), 3)

    def test_geen_bestellingen_mee(self) -> None:
        data = export_tenant_content(self.tenant)
        self.assertNotIn("orders", data)
        import_tenant_content(data, self.other_tenant)
        self.assertFalse(Order.objects.filter(tenant=self.other_tenant).exists())

    def test_oude_export_zonder_keuzelijsten(self) -> None:
        data = export_tenant_content(self.tenant)
        data.pop("keuzelijsten")
        data.pop("product_keuzelijsten")
        data["product_options"] = [r for r in data["product_options"] if r["product_source_pk"]]
        for r in data["product_options"]:
            r.pop("lijst_source_pk")
        import_tenant_content(data, self.other_tenant)
        coupe = Product.objects.get(tenant=self.other_tenant, sku="CP")
        self.assertEqual(ProductOption.objects.get(product=coupe).lijst.naam, "Opties")
