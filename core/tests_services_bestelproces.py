"""Tests voor core.services.bestelproces.shipping_fee_for_display."""

from __future__ import annotations

from decimal import Decimal

from accounts.models import CustomerAccount
from core.services.bestelproces import shipping_fee_for_display
from core.test_base import MadeFlowTestCase
from products.models import PriceCategory, Product, ProductPrice


class ShippingFeeForDisplayTest(MadeFlowTestCase):
    """De webshop toont de verzendprijs op dezelfde basis als de productprijzen."""

    def setUp(self) -> None:
        super().setUp()
        self.shipping_product = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            sku="SHIP-DISP",
            is_active=True,
            is_shipping_fee=True,
            vat_category=self.vat_laag,
        )
        # Horeca2: 2,50 incl op 9% staat opgeslagen als 2,293578 excl.
        ProductPrice.objects.create(
            product=self.shipping_product,
            category=self.price_category,
            price=Decimal("2.293578"),
        )

    def test_incl_categorie_toont_incl_btw(self) -> None:
        """Was het lek: het scherm toonde 2,29 terwijl de server 2,50 rekent."""
        fee = shipping_fee_for_display(self.tenant, self.price_category, None)

        assert fee is not None
        self.assertEqual(fee.price, Decimal("2.50"))
        self.assertEqual(fee.vat_rate, Decimal("0.09"))

    def test_excl_categorie_toont_excl_zoals_de_producten(self) -> None:
        """B2B-categorie die excl toont, krijgt de verzendprijs ook excl."""
        b2b = PriceCategory.objects.create(
            tenant=self.tenant, slug="b2b-disp", name="B2B", display_incl_vat=False
        )
        ProductPrice.objects.create(
            product=self.shipping_product, category=b2b, price=Decimal("4.50")
        )

        fee = shipping_fee_for_display(self.tenant, b2b, None)

        assert fee is not None
        self.assertEqual(fee.price, Decimal("4.50"))

    def test_korting_op_verzending_gaat_voor_de_btw(self) -> None:
        """10% korting op excl, daarna btw: 2,293578 -> 2,06 excl -> 2,25 incl."""
        account = CustomerAccount(
            discount_percentage=Decimal("10"), discount_includes_shipping=True
        )

        fee = shipping_fee_for_display(self.tenant, self.price_category, account)

        assert fee is not None
        self.assertEqual(fee.price, Decimal("2.25"))

    def test_geen_actief_verzendproduct_geeft_none(self) -> None:
        self.shipping_product.is_active = False
        self.shipping_product.save(update_fields=["is_active"])

        self.assertIsNone(shipping_fee_for_display(self.tenant, self.price_category, None))
