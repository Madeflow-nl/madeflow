"""Verzendproduct per soort: deterministisch, tenant-gescoped, fail-closed."""

from __future__ import annotations

from decimal import Decimal

from django.db import IntegrityError, transaction

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from pricing.utils import incl_to_excl
from products.models import Product, ProductPrice
from products.services.verzendproduct import (
    ensure_toeslagproduct,
    ensure_verzendproduct,
    verzendproduct_voor,
)
from products.utils import ensure_shipping_product


class VerzendproductVoorTests(MadeFlowTestCase):
    def _verzend(self, naam: str, soort: str = "bezorgen", actief: bool = True) -> Product:
        return Product.objects.create(
            tenant=self.tenant,
            name=naam,
            sku=f"S-{naam}",
            is_shipping_fee=True,
            shipping_kind=soort,
            is_active=actief,
            vat_category=self.vat_laag,
        )

    def test_bestaand_verzendproduct_is_soort_bezorgen(self) -> None:
        product = ensure_shipping_product(self.tenant)
        self.assertEqual(product.shipping_kind, "bezorgen")
        self.assertEqual(verzendproduct_voor(self.tenant, "bezorgen"), product)

    def test_brievenbuspakje_wint_niet_op_alfabet(self) -> None:
        self._verzend("Brievenbuspakje", "brievenbuspakje")
        verzend = self._verzend("Verzendkosten")
        self.assertEqual(verzendproduct_voor(self.tenant, "bezorgen"), verzend)

    def test_inactief_verzendproduct_telt_niet(self) -> None:
        self._verzend("Pakket", "pakket", actief=False)
        self.assertIsNone(verzendproduct_voor(self.tenant, "pakket"))

    def test_onbekende_soort_faalt(self) -> None:
        for soort in ("gratis", "", None):
            with self.subTest(soort=soort), self.assertRaises(ValueError):
                verzendproduct_voor(self.tenant, soort)  # type: ignore[arg-type]

    def test_geen_product_voor_soort_geeft_none(self) -> None:
        self.assertIsNone(verzendproduct_voor(self.tenant, "brievenbuspakje"))

    def test_tweede_actief_product_zelfde_soort_faalt(self) -> None:
        self._verzend("Pakket", "pakket")
        with transaction.atomic(), self.assertRaises(IntegrityError):
            self._verzend("Pakket twee", "pakket")

    def test_ensure_verzendproduct_maakt_laag_btw(self) -> None:
        pakket = ensure_verzendproduct(self.tenant, "pakket")
        assert pakket.vat_category is not None
        self.assertEqual(pakket.vat_category.slug, "laag")
        self.assertEqual(pakket.shipping_kind, "pakket")
        prijs = ProductPrice.objects.get(product=pakket, category__slug="retail")
        self.assertEqual(prijs.price, Decimal("0.00"))
        self.assertEqual(ensure_verzendproduct(self.tenant, "pakket"), pakket)
        self.assertEqual(verzendproduct_voor(self.tenant, "pakket"), pakket)

    def test_retourlabel_startprijs_en_bestaande_prijs_blijft(self) -> None:
        label = ensure_verzendproduct(self.tenant, "retourlabel")
        prijs = ProductPrice.objects.get(product=label, category__slug="retail")
        self.assertEqual(prijs.price, incl_to_excl(Decimal("8.95"), Decimal("0.09")))
        ProductPrice.objects.filter(pk=prijs.pk).update(price=Decimal("5.00"))
        ensure_verzendproduct(self.tenant, "retourlabel")
        prijs.refresh_from_db()
        self.assertEqual(prijs.price, Decimal("5.00"))

    def test_ensure_verzendproduct_weigert_bezorgen(self) -> None:
        with self.assertRaises(ValueError):
            ensure_verzendproduct(self.tenant, "bezorgen")
        self.assertFalse(Product.objects.filter(tenant=self.tenant, sku="SHIP-001").exists())


class VerzendproductTenantTests(TwoTenantTestCase):
    def test_tenant_isolatie(self) -> None:
        ensure_verzendproduct(self.other_tenant, "pakket")
        self.assertIsNone(verzendproduct_voor(self.tenant, "pakket"))
        eigen = ensure_verzendproduct(self.tenant, "pakket")
        assert eigen.vat_category is not None
        self.assertEqual(eigen.vat_category.tenant, self.tenant)
        self.assertEqual(verzendproduct_voor(self.tenant, "pakket"), eigen)

    def test_toeslagproduct_per_tenant(self) -> None:
        ander = ensure_toeslagproduct(self.other_tenant)
        eigen = ensure_toeslagproduct(self.tenant)
        self.assertNotEqual(ander.pk, eigen.pk)
        self.assertEqual(eigen.tenant, self.tenant)
        assert eigen.vat_category is not None
        self.assertEqual(eigen.vat_category.tenant, self.tenant)


class ToeslagproductTests(MadeFlowTestCase):
    def test_maakt_verzendregel_met_laag_btw(self) -> None:
        product = ensure_toeslagproduct(self.tenant)
        self.assertEqual(product.name, "Toeslag kleine bestelling")
        self.assertTrue(product.is_shipping_fee)
        self.assertTrue(product.is_active)
        self.assertEqual(product.shipping_kind, "kleine_bestelling")
        assert product.vat_category is not None
        self.assertEqual(product.vat_category.rate, Decimal("0.09"))

    def test_idempotent(self) -> None:
        self.assertEqual(ensure_toeslagproduct(self.tenant), ensure_toeslagproduct(self.tenant))
        self.assertEqual(
            Product.objects.filter(tenant=self.tenant, shipping_kind="kleine_bestelling").count(),
            1,
        )

    def test_geen_prijs_en_buiten_de_verzendsoorten(self) -> None:
        product = ensure_toeslagproduct(self.tenant)
        self.assertFalse(ProductPrice.objects.filter(product=product).exists())
        with self.assertRaises(ValueError):
            verzendproduct_voor(self.tenant, "kleine_bestelling")

    def test_bestaat_naast_bezorgen(self) -> None:
        bezorgen = ensure_shipping_product(self.tenant)
        ensure_toeslagproduct(self.tenant)
        self.assertEqual(verzendproduct_voor(self.tenant, "bezorgen"), bezorgen)
