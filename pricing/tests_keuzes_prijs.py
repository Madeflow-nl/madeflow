"""Meerprijs en btw van een gedeelde keuze in prijs- en actiepaden (PLAN_KEUZELIJSTEN COMMIT_11).

Een keuze in een gedeelde lijst heeft zelf geen product: de btw komt van het bestelde product,
de meerprijs uit ``resolve_option_adjustment``. Actiecode-quote en orderregel rekenen gelijk.
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from orders.services.order_line_pricing import _price_product_line
from products.models import (
    Keuzelijst,
    Product,
    ProductKeuzelijst,
    ProductOption,
    ProductPrice,
    VatCategory,
)
from promotions.services.quote_basket import BasketLine, basket_subtotal_incl


class GedeeldeKeuzePrijsTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.hoog = VatCategory.objects.create(
            tenant=self.tenant, name="Hoog", slug="hoog-k11", rate=Decimal("0.21")
        )
        self.lijst = Keuzelijst.objects.create(tenant=self.tenant, naam="Extra")
        self.slagroom = ProductOption.objects.create(
            lijst=self.lijst, name="Slagroom", price_adjustment=Decimal("1.00")
        )
        self.ijs = self._product("IJs", self.vat_laag)
        self.koffie = self._product("Koffie", self.hoog)

    def _product(self, naam: str, btw: VatCategory) -> Product:
        p = Product.objects.create(tenant=self.tenant, name=naam, vat_category=btw)
        ProductPrice.objects.create(product=p, category=self.price_category, price=Decimal("2.00"))
        ProductKeuzelijst.objects.create(tenant=self.tenant, product=p, lijst=self.lijst)
        return p

    def test_btw_van_de_keuze_volgt_het_product(self) -> None:
        ijs = _price_product_line(self.ijs, 1, self.price_category, [self.slagroom.pk])
        koffie = _price_product_line(self.koffie, 1, self.price_category, [self.slagroom.pk])
        self.assertEqual(ijs.selected_options[0]["price_incl"], "1.09")
        self.assertEqual(koffie.selected_options[0]["price_incl"], "1.21")

    def test_actiecode_quote_rekent_gelijk_met_de_orderregel(self) -> None:
        regel = _price_product_line(self.koffie, 2, self.price_category, [self.slagroom.pk])
        quote = basket_subtotal_incl(
            self.tenant,
            [BasketLine(product_id=self.koffie.pk, quantity=2, option_ids=(self.slagroom.pk,))],
            self.price_category,
            None,
        )
        self.assertEqual(quote, regel.total_price + regel.total_tax)

    def test_gedeelde_keuze_zonder_product_heeft_geen_eigen_btw(self) -> None:
        self.assertIsNone(self.slagroom.product)
        self.assertEqual(self.slagroom.price_adjustment_incl, Decimal("1.00"))
