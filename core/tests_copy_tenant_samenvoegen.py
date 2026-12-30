"""copy_tenant_content --samenvoegen (docs/features/copy-tenant-content.md)."""

from __future__ import annotations

from decimal import Decimal

from branding.models import BrandKit
from core.management.commands._copy_tenant_export import export_tenant_content
from core.management.commands._copy_tenant_samenvoegen import samenvoegen
from core.test_base import TwoTenantTestCase
from products.models import PriceCategory, Product, ProductCategory, ProductPrice, VatCategory


class SamenvoegenTests(TwoTenantTestCase):
    """Bron = self.tenant (de winkel), doel = self.other_tenant (de levende webshop)."""

    def setUp(self) -> None:
        super().setUp()
        self.cat = ProductCategory.objects.create(tenant=self.tenant, name="Meel", slug="meel")
        self.meel = Product.objects.create(
            tenant=self.tenant, name="Roggemeel", vat_category=self.vat_laag
        )
        self.meel.categories.add(self.cat)
        ProductPrice.objects.create(
            product=self.meel, category=self.price_category, price=Decimal("3.21")
        )
        self.dubbel = Product.objects.create(
            tenant=self.tenant, name="Broodmes", vat_category=self.vat_laag
        )
        self.pakket = Product.objects.create(
            tenant=self.tenant,
            name="Pakket",
            is_shipping_fee=True,
            shipping_kind="pakket",
            vat_category=self.vat_laag,
        )
        # Het doel heeft al een broodmes (met eigen prijs) en een eigen huisstijl.
        self.doel_mes = Product.objects.create(
            tenant=self.other_tenant, name="Broodmes", vat_category=self.other_vat_laag
        )
        ProductPrice.objects.create(
            product=self.doel_mes, category=self.other_price_category, price=Decimal("40.00")
        )
        BrandKit.objects.update_or_create(
            tenant=self.other_tenant, defaults={"font_preset": "playful"}
        )
        BrandKit.objects.update_or_create(tenant=self.tenant, defaults={"font_preset": "warm"})
        for pc in PriceCategory.objects.filter(tenant__in=[self.tenant, self.other_tenant]):
            pc.is_default = pc.slug == "retail"
            pc.save(update_fields=["is_default"])
        if not VatCategory.objects.filter(
            tenant=self.other_tenant, rate=self.vat_laag.rate
        ).exists():
            self.skipTest("testbasis heeft geen gelijk btw-tarief bij het doel")

    def _voeg_samen(self) -> dict[str, str]:
        data = export_tenant_content(self.tenant)
        _report, kaart = samenvoegen(data, self.other_tenant)
        return kaart

    def test_huisstijl_en_naam_van_het_doel_blijven(self) -> None:
        naam = self.other_tenant.name
        self._voeg_samen()
        self.other_tenant.refresh_from_db()
        self.assertEqual(self.other_tenant.name, naam)
        self.assertEqual(BrandKit.objects.get(tenant=self.other_tenant).font_preset, "playful")

    def test_nieuw_product_komt_mee_uit_de_productie_met_prijs(self) -> None:
        kaart = self._voeg_samen()
        nieuw = Product.objects.get(tenant=self.other_tenant, name="Roggemeel")
        self.assertTrue(nieuw.exclude_from_production)
        self.assertEqual(
            ProductPrice.objects.get(product=nieuw, category=self.other_price_category).price,
            Decimal("3.21"),
        )
        self.assertEqual(kaart[f"/product/{self.meel.pk}/"], f"/product/{nieuw.pk}/")
        self.assertIn("categorie:meel", kaart)

    def test_dubbel_product_het_doel_wint(self) -> None:
        kaart = self._voeg_samen()
        self.assertEqual(
            Product.objects.filter(tenant=self.other_tenant, name="Broodmes").count(), 1
        )
        self.assertEqual(kaart[f"/product/{self.dubbel.pk}/"], f"/product/{self.doel_mes.pk}/")
        self.assertEqual(
            ProductPrice.objects.get(
                product=self.doel_mes, category=self.other_price_category
            ).price,
            Decimal("40.00"),
        )

    def test_postverzending_komt_mee_als_het_doel_hem_niet_heeft(self) -> None:
        self._voeg_samen()
        self.assertTrue(
            Product.objects.filter(
                tenant=self.other_tenant, is_shipping_fee=True, shipping_kind="pakket"
            ).exists()
        )

    def test_twee_keer_draaien_maakt_niets_dubbel(self) -> None:
        self._voeg_samen()
        aantal = Product.objects.filter(tenant=self.other_tenant).count()
        self._voeg_samen()
        self.assertEqual(Product.objects.filter(tenant=self.other_tenant).count(), aantal)


class SamenvoegenSkuTests(SamenvoegenTests):
    def test_zelfde_automatische_sku_ander_product_is_geen_dubbel(self) -> None:
        recept = Product.objects.create(
            tenant=self.tenant, name="Desembrood, recept", sku="SKU-0777"
        )
        Product.objects.create(tenant=self.other_tenant, name="Broodje van De Wilg", sku="SKU-0777")
        kaart = self._voeg_samen()
        nieuw = Product.objects.get(tenant=self.other_tenant, name="Desembrood, recept")
        self.assertEqual(kaart[f"/product/{recept.pk}/"], f"/product/{nieuw.pk}/")
        self.assertNotEqual(nieuw.sku, "SKU-0777")
