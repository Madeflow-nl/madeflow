"""Een bonproduct met varianten (€ 10, € 25, € 50): de variant is ook een bon (koude blik 2, punt 1)."""

from __future__ import annotations

from decimal import Decimal

from core.constants import GIFT_VOUCHER_LEDGER_CATEGORY
from core.test_base import MadeFlowTestCase
from kassa.services.cadeaubon import bonregels_voor_kassa
from orders.services.accounting_lines import ledger_category_for_line
from products.models import Product, ProductCategory
from vouchers.services.issuance import is_voucher_line, vouchers_for_order
from vouchers.tests_hulp import (
    maak_bonproduct,
    maak_bonvariant,
    maak_product,
    verkoop,
    zet_bonnen_aan,
)


class BonvariantTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        zet_bonnen_aan(self.tenant)
        self.variant = maak_bonvariant(self.tenant, self.price_category, "25.00")

    def test_verkochte_variant_wordt_een_bon_van_de_variantprijs(self) -> None:
        order = verkoop(self.tenant, [{"product_id": self.variant.pk, "quantity": 1}]).order
        (bon,) = vouchers_for_order(order)
        self.assertEqual(bon.initial_amount, Decimal("25.00"))

    def test_variant_boekt_als_tegoed_net_als_het_hoofdproduct(self) -> None:
        order = verkoop(self.tenant, [{"product_id": self.variant.pk, "quantity": 1}]).order
        regel = order.lines.get()
        self.assertTrue(is_voucher_line(regel))
        self.assertEqual(ledger_category_for_line(regel), GIFT_VOUCHER_LEDGER_CATEGORY)

    def test_variant_met_een_eigen_code_houdt_die(self) -> None:
        eigen = ProductCategory.objects.create(
            tenant=self.tenant, name="Eigen", ledger_category="8000"
        )
        self.variant.categories.add(eigen)
        order = verkoop(self.tenant, [{"product_id": self.variant.pk, "quantity": 1}]).order
        self.assertEqual(ledger_category_for_line(order.lines.get()), "8000")
        self.assertEqual(vouchers_for_order(order), [])

    def test_gewone_variant_erft_geen_andere_code_van_het_hoofdproduct(self) -> None:
        """Alleen tegoedbon erft: de boeking van andere varianten blijft zoals hij was."""
        hoofd = maak_product(self.tenant, self.price_category, self.vat_laag)
        brood = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", ledger_category="8001"
        )
        hoofd.categories.add(brood)
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Coupe",
            variant_name="groot",
            parent=hoofd,
            is_active=True,
            vat_category=self.vat_laag,
        )
        from products.models import ProductPrice

        ProductPrice.objects.create(
            product=variant, category=self.price_category, price=Decimal("5")
        )
        order = verkoop(self.tenant, [{"product_id": variant.pk, "quantity": 1}]).order
        self.assertEqual(ledger_category_for_line(order.lines.get()), "0000")

    def test_kassa_weet_dat_de_variant_een_bon_is(self) -> None:
        self.assertIn(self.variant.pk, bonregels_voor_kassa(self.tenant)["producten"])


class BonproductInTweeCategorieenTests(MadeFlowTestCase):
    """Bonproduct ook in een gewone categorie met een lager id (koude blik trein, punt 5)."""

    def setUp(self) -> None:
        super().setUp()
        zet_bonnen_aan(self.tenant)
        # De gewone categorie bestaat eerst (lager id), de boncategorie komt erbij.
        self.cadeaus = ProductCategory.objects.create(
            tenant=self.tenant, name="Cadeaus", ledger_category="8000"
        )
        self.product = maak_bonproduct(self.tenant, self.price_category, "25.00")
        self.product.categories.add(self.cadeaus)

    def test_tegoedbon_wint_van_de_categorie_met_het_laagste_id(self) -> None:
        order = verkoop(self.tenant, [{"product_id": self.product.pk, "quantity": 1}]).order
        regel = order.lines.get()
        self.assertEqual(ledger_category_for_line(regel), GIFT_VOUCHER_LEDGER_CATEGORY)
        self.assertTrue(is_voucher_line(regel))
        (bon,) = vouchers_for_order(order)
        self.assertEqual(bon.initial_amount, Decimal("25.00"))

    def test_kassa_en_server_zijn_het_eens(self) -> None:
        self.assertIn(self.product.pk, bonregels_voor_kassa(self.tenant)["producten"])
