"""Mandbedrag van de actiecode-quote: opties en tekst-toeslag zoals het plaatsen, recept gratis."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import TwoTenantTestCase
from orders.services.order_line_pricing import _price_product_line
from products.models import Product, ProductOption, ProductPrice
from promotions.services.quote_basket import BasketLine, basket_subtotal_incl


class BasketSubtotalTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.taart = Product.objects.create(
            tenant=self.tenant,
            name="Taart",
            is_active=True,
            vat_category=self.vat_laag,
            allows_custom_text=True,
            custom_text_fee=Decimal("2.29"),
        )
        ProductPrice.objects.create(
            product=self.taart, category=self.price_category, price=Decimal("18.35")
        )
        self.optie = ProductOption.objects.create(
            product=self.taart, name="Slagroom", price_adjustment=Decimal("1.00")
        )

    def _subtotal(self, *lines: BasketLine) -> Decimal:
        return basket_subtotal_incl(self.tenant, lines, self.price_category, None)

    def test_same_line_amount_as_placing_the_order(self) -> None:
        for option_ids, text in (((), False), ((), True), ((self.optie.pk,), True)):
            with self.subTest(option_ids=option_ids, text=text):
                pricing = _price_product_line(
                    self.taart,
                    3,
                    self.price_category,
                    list(option_ids),
                    "Hoera" if text else None,
                )
                line = BasketLine(self.taart.pk, 3, option_ids, text)
                self.assertEqual(self._subtotal(line), pricing.total_price + pricing.total_tax)
        self.assertEqual(self._subtotal(BasketLine(self.taart.pk, 1, (), True)), Decimal("22.50"))

    def test_text_on_product_without_text_and_recipe_add_nothing(self) -> None:
        Product.objects.filter(pk=self.taart.pk).update(allows_custom_text=False)
        self.assertEqual(self._subtotal(BasketLine(self.taart.pk, 1, (), True)), Decimal("20.00"))
        Product.objects.filter(pk=self.taart.pk).update(is_digitaal=True)
        self.assertEqual(self._subtotal(BasketLine(self.taart.pk, 1)), Decimal("0"))

    def test_foreign_product_is_refused(self) -> None:
        other = Product.objects.create(tenant=self.other_tenant, name="Ander", is_active=True)
        with self.assertRaises(ValueError):
            self._subtotal(BasketLine(other.pk, 1))
