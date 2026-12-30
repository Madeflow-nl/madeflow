"""Service-test voor `schone_custom_text` (tekstregel zonder OrderLine)."""

from __future__ import annotations

from core.test_base import MadeFlowTestCase
from orders.services.custom_text_pricing import (
    CustomTextPricingError,
    schone_custom_text,
    tekst_filter,
    tekst_voor_regel,
    zet_tekst,
)
from products.models import Product


class SchoneCustomTextTests(MadeFlowTestCase):
    """`schone_custom_text`: dezelfde regel zonder OrderLine (voor vaste regels)."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            name="Chocoladetaart", tenant=self.tenant, allows_custom_text=True
        )

    def test_trimt_en_geeft_none_bij_leeg(self) -> None:
        self.assertEqual(schone_custom_text(self.product, "  Voor opa "), "Voor opa")
        self.assertIsNone(schone_custom_text(self.product, "   "))
        self.assertIsNone(schone_custom_text(self.product, None))

    def test_weigert_zelfde_als_apply(self) -> None:
        with self.assertRaises(CustomTextPricingError):
            schone_custom_text(self.product, "x" * 31)
        self.product.allows_custom_text = False
        with self.assertRaises(CustomTextPricingError):
            schone_custom_text(self.product, "Voor opa")


class AddOrderLineTekstTests(MadeFlowTestCase):
    """`add_order_line(custom_text=...)`: tekst en toeslag, samenvoegen alleen bij dezelfde tekst."""

    def setUp(self) -> None:
        super().setUp()
        from decimal import Decimal

        from django.utils import timezone

        from orders.models import Order
        from products.models import ProductPrice

        self.product = Product.objects.create(
            name="Taart",
            tenant=self.tenant,
            vat_category=self.vat_laag,
            allows_custom_text=True,
            custom_text_fee=Decimal("2.00"),
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("20.00")
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )

    def _voeg_toe(self, tekst: str | None) -> None:
        from orders.services.order_edit import OrderEditService

        OrderEditService().add_order_line(self.order, self.product.pk, 1, custom_text=tekst)

    def test_tekst_en_toeslag(self) -> None:
        from decimal import Decimal

        self._voeg_toe("Voor opa")
        regel = self.order.lines.get()
        self.assertEqual(regel.custom_text, "Voor opa")
        self.assertEqual(regel.custom_text_fee, Decimal("2.00"))
        self.assertEqual(regel.unit_price, Decimal("22.00"))

    def test_samenvoegen_alleen_bij_dezelfde_tekst(self) -> None:
        self._voeg_toe("Voor opa")
        self._voeg_toe("Voor opa")
        self._voeg_toe(None)
        regels = sorted((r.custom_text or "", r.quantity) for r in self.order.lines.all())
        self.assertEqual(regels, [("", 1), ("Voor opa", 2)])

    def test_tekst_op_product_zonder_tekst_weigert(self) -> None:
        self.product.allows_custom_text = False
        self.product.save(update_fields=["allows_custom_text"])
        with self.assertRaises(ValueError):
            self._voeg_toe("Voor opa")

    def test_helpers_rechtstreeks(self) -> None:
        from decimal import Decimal

        from orders.models import OrderLine

        self.assertEqual(
            tekst_voor_regel(self.product, "  Voor opa "), ("Voor opa", Decimal("2.00"))
        )
        self.assertEqual(tekst_voor_regel(self.product, ""), (None, Decimal("0.00")))
        self.assertEqual(self.order.lines.filter(tekst_filter(None)).count(), 0)
        regel = OrderLine(
            order=self.order, product=self.product, quantity=1, unit_price=Decimal("1")
        )
        zet_tekst(regel, self.product, "Voor opa", vat_rate=Decimal("0.09"), incl=True)
        self.assertEqual(regel.custom_text, "Voor opa")
        self.assertEqual(regel.custom_text_fee_incl, Decimal("2.18"))
        leeg = OrderLine(
            order=self.order, product=self.product, quantity=1, unit_price=Decimal("1")
        )
        zet_tekst(leeg, self.product, None, vat_rate=Decimal("0.09"), incl=True)
        self.assertIsNone(leeg.custom_text)
