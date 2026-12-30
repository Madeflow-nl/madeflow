"""Bestel opnieuw en de receptlink bij recepten per mail (docs/features/digitale-download.md).

Een recept heeft geen prijsrij: het komt gratis, één keer en met ``is_digitaal`` in
het mandje, zodat de checkout er een download van maakt. Zonder pdf valt het weg.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import override_settings
from django.utils import timezone

from api.tests.test_webshop_order_digitaal import _DigitaalBase
from customers.models import Customer
from orders.models import Order, OrderLine
from products.models import Product
from shop.services.reorder import build_cart_items_from_order


class ReorderReceptTests(_DigitaalBase):
    def _order(self, producten: list[Product]) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=Customer.objects.create(tenant=self.tenant, name="Anne"),
            status="completed",
            fulfilment_type="digital",
            order_date=timezone.now(),
            total=Decimal("0.00"),
            total_tax=Decimal("0.00"),
        )
        for product in producten:
            OrderLine.objects.create(
                order=order,
                product=product,
                quantity=1,
                unit_price=Decimal("0"),
                total_price=Decimal("0"),
                total_tax=Decimal("0"),
                tax_rate=Decimal("0.09"),
            )
        return order

    def test_recept_gratis_en_digitaal_in_het_mandje(self) -> None:
        items, overgeslagen = build_cart_items_from_order(self._order([self.recept]))
        self.assertEqual(overgeslagen, 0)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["product_id"], self.recept.pk)
        self.assertEqual(items[0]["price"], "0.00")
        self.assertEqual(items[0]["quantity"], 1)
        self.assertTrue(items[0]["is_digitaal"])

    def test_ook_via_de_prijslijst_van_mijn_bestellingen(self) -> None:
        items, overgeslagen = build_cart_items_from_order(
            self._order([self.recept]), price_lookup={}
        )
        self.assertEqual((len(items), overgeslagen), (1, 0))

    def test_recept_zonder_pdf_valt_weg(self) -> None:
        Product.objects.filter(pk=self.recept.pk).update(download_bestand="")
        items, overgeslagen = build_cart_items_from_order(self._order([self.recept]))
        self.assertEqual((items, overgeslagen), ([], 1))


@override_settings(ROOT_URLCONF="shop.urls")
class ReceptLinkVoorCrawlersTests(_DigitaalBase):
    def test_receptpagina_voor_een_crawler(self) -> None:
        response = self.client.get(
            f"/product/{self.recept.pk}/", HTTP_USER_AGENT="facebookexternalhit/1.1"
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Speltbrood, recept")
