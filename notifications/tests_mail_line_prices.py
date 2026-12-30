"""Stukprijs en regeltotaal in de productregels van ordermails.

Fout (sep 2026): de mail toonde de stukprijs EXCL btw naast een regeltotaal
INCL btw ("2 x EUR 1,83 ... EUR 4,00"). `_build_order_lines` geeft nu beide in
de btw-stand van de order (`lines_include_vat`): consument incl (snapshot,
opties en teksttoeslag in de stukprijs), zakelijk excl (gelijk aan de factuur).
Invariant: stukprijs x aantal = regeltotaal.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.db import connection
from django.template.loader import render_to_string
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from customers.models import Customer
from notifications.context._helpers import _build_order_lines
from orders.models import Order, OrderLine, PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from orders.services.order_line_writer import create_gift_order_line
from products.models import PriceCategory, Product, ProductOption, ProductPrice, VatCategory

from .tests_templates import _base_context


def _eur(value: str) -> Decimal:
    """'4,00' -> Decimal('4.00')."""
    return Decimal(value.replace(",", "."))


class _LinePricesBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vat_hoog = VatCategory.objects.get(slug="hoog", tenant=self.tenant)
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="afhaal", type="pickup", is_active=True
        )
        self.consument = Customer.objects.create(
            tenant=self.tenant, name="Consument", price_category=self.price_category
        )

    def _product(self, name: str, vat: VatCategory, price: str, **kwargs: object) -> Product:
        product = Product.objects.create(tenant=self.tenant, name=name, vat_category=vat, **kwargs)
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal(price)
        )
        return product

    def _order(
        self, customer: Customer, lines: list[OrderLineInput], category: PriceCategory
    ) -> Order:
        order, _ = create_order(
            customer=customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            tenant=self.tenant,
            price_category_slug=category.slug,
            pickup_date=date.today() + timedelta(days=7),
            pickup_location=self.location,
        )
        return order

    def assertUnitTimesQtyIsTotal(self, data: dict[str, object]) -> None:
        unit = _eur(str(data["unit_price"]))
        total = _eur(str(data["line_total"]))
        self.assertEqual(unit * int(str(data["quantity"])), total, data)


class ConsumentLinePricesTests(_LinePricesBase):
    """Consument (display_incl_vat): stukprijs en regeltotaal allebei incl btw."""

    def test_9_procent_stukprijs_is_incl_snapshot(self) -> None:
        # 2,00 incl getikt -> 1,834862 excl opgeslagen; mail moet 2 x 2,00 = 4,00 tonen.
        brood = self._product("Brood", self.vat_laag, "1.834862")
        order = self._order(
            self.consument, [OrderLineInput(product_id=brood.pk, quantity=2)], self.price_category
        )
        data = _build_order_lines(order)[0]
        self.assertEqual(data["unit_price"], "2,00")
        self.assertEqual(data["line_total"], "4,00")

    def test_21_procent_stukprijs_is_incl(self) -> None:
        # 3,50 incl bij 21% -> 2,892562 excl.
        taart = self._product("Taart", self.vat_hoog, "2.892562")
        order = self._order(
            self.consument, [OrderLineInput(product_id=taart.pk, quantity=3)], self.price_category
        )
        data = _build_order_lines(order)[0]
        self.assertEqual(data["unit_price"], "3,50")
        self.assertEqual(data["line_total"], "10,50")

    def test_optie_en_teksttoeslag_zitten_in_stukprijs(self) -> None:
        taart = self._product(
            "Taart",
            self.vat_laag,
            "1.834862",
            custom_text_fee=Decimal("0.458716"),
            allows_custom_text=True,
        )
        optie = ProductOption.objects.create(
            product=taart, name="Gesneden", price_adjustment=Decimal("0.50")
        )
        order = self._order(
            self.consument,
            [
                OrderLineInput(
                    product_id=taart.pk,
                    quantity=3,
                    selected_option_ids=[optie.pk],
                    custom_text="Hoera",
                )
            ],
            self.price_category,
        )
        line = order.lines.get()
        data = _build_order_lines(order)[0]
        # Basis 2,00 + optie 0,55 + tekst 0,50 = 3,05 per stuk (incl, 9%).
        self.assertEqual(data["unit_price"], "3,05")
        self.assertEqual(_eur(data["line_total"]), line.line_total_incl_vat)
        self.assertUnitTimesQtyIsTotal(data)

    def test_regels_tellen_op_tot_ordertotaal(self) -> None:
        brood = self._product("Brood", self.vat_laag, "1.834862")
        taart = self._product("Taart", self.vat_hoog, "2.892562")
        order = self._order(
            self.consument,
            [
                OrderLineInput(product_id=brood.pk, quantity=2),
                OrderLineInput(product_id=taart.pk, quantity=1),
            ],
            self.price_category,
        )
        order.refresh_from_db()
        lines = _build_order_lines(order)
        for data in lines:
            self.assertUnitTimesQtyIsTotal(data)
        self.assertEqual(sum(_eur(d["line_total"]) for d in lines), order.total)

    def test_oude_regel_zonder_snapshot_valt_terug_op_property(self) -> None:
        brood = self._product("Brood", self.vat_laag, "1.834862")
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.consument,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("4.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=brood,
            quantity=2,
            unit_price=Decimal("1.834862"),
            unit_price_incl=None,
            total_price=Decimal("3.67"),
            total_tax=Decimal("0.33"),
            tax_rate=Decimal("0.09"),
        )
        data = _build_order_lines(order)[0]
        self.assertEqual(data["unit_price"], "2,00")
        self.assertEqual(data["line_total"], "4,00")

    def test_cadeauregel_blijft_nul(self) -> None:
        brood = self._product("Brood", self.vat_laag, "1.834862")
        cadeau = self._product("Cadeaubroodje", self.vat_laag, "1.834862")
        order = self._order(
            self.consument, [OrderLineInput(product_id=brood.pk, quantity=1)], self.price_category
        )
        create_gift_order_line(order, cadeau, self.price_category)
        gift = next(d for d in _build_order_lines(order) if d["product_name"] == "Cadeaubroodje")
        self.assertEqual(gift["unit_price"], "0,00")
        self.assertEqual(gift["line_total"], "0,00")

    def test_vrije_regel_zonder_product(self) -> None:
        order = self._order(
            self.consument,
            [
                OrderLineInput(
                    free_amount=Decimal("2.50"),
                    incl_vat=True,
                    quantity=4,
                    vat_category_id=self.vat_laag.pk,
                    description="Statiegeld",
                )
            ],
            self.price_category,
        )
        data = _build_order_lines(order)[0]
        self.assertEqual(data["product_name"], "Statiegeld")
        self.assertEqual(data["unit_price"], "2,50")
        self.assertEqual(data["line_total"], "10,00")

    def test_querybudget_blijft_een_query(self) -> None:
        brood = self._product("Brood", self.vat_laag, "1.834862")
        order = self._order(
            self.consument,
            [OrderLineInput(product_id=brood.pk, quantity=1) for _ in range(3)],
            self.price_category,
        )
        order = Order.objects.get(pk=order.pk)
        with CaptureQueriesContext(connection) as ctx:
            _build_order_lines(order)
        self.assertEqual(len(ctx), 1)

    def test_mail_toont_incl_stukprijs(self) -> None:
        brood = self._product("Brood", self.vat_laag, "1.834862")
        order = self._order(
            self.consument, [OrderLineInput(product_id=brood.pk, quantity=2)], self.price_category
        )
        ctx = _base_context()
        ctx["order_lines"] = _build_order_lines(order)
        html = render_to_string("emails/components/_product_rows.html", ctx)
        self.assertIn("2&nbsp;x&nbsp;&euro;&nbsp;2,00", html)
        self.assertIn("&euro;4,00", html)
        self.assertNotIn("1,83", html)

    def test_stukprijs_onder_de_naam_en_vaste_breedte_voor_het_bedrag(self) -> None:
        # Proton Mail heft nowrap op; met een eigen aantal-kolom brak "€10,41" op een
        # iPhone in stukken (30 sep 2026). Drie cellen per regel: foto, naam met
        # stukprijs eronder, bedrag met een vaste breedte als HTML-attribuut.
        import re

        brood = self._product("Brood", self.vat_laag, "1.834862")
        order = self._order(
            self.consument, [OrderLineInput(product_id=brood.pk, quantity=2)], self.price_category
        )
        ctx = _base_context()
        ctx["order_lines"] = _build_order_lines(order)
        html = render_to_string("emails/components/_product_rows.html", ctx)
        cellen = re.findall(r"<td\b.*?</td>", html, flags=re.S)
        self.assertEqual(len(cellen), 3)
        self.assertIn("Brood", cellen[1])
        self.assertIn("2&nbsp;x&nbsp;&euro;&nbsp;2,00", cellen[1])
        self.assertIn('width="64"', cellen[2])
        self.assertIn("&euro;4,00", cellen[2])


class ZakelijkLinePricesTests(_LinePricesBase):
    """Zakelijk (excl-weergave): stukprijs en regeltotaal allebei excl, als de factuur."""

    def setUp(self) -> None:
        super().setUp()
        self.wholesale = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Wholesale",
            slug="wholesale",
            display_incl_vat=False,
            is_active=True,
        )
        self.zakelijk = Customer.objects.create(
            tenant=self.tenant, name="Horeca BV", price_category=self.wholesale
        )

    def _b2b_product(self, name: str, vat: VatCategory, price: str) -> Product:
        product = Product.objects.create(tenant=self.tenant, name=name, vat_category=vat)
        ProductPrice.objects.create(product=product, category=self.wholesale, price=Decimal(price))
        return product

    def test_excl_stukprijs_en_excl_regeltotaal(self) -> None:
        brood = self._b2b_product("Brood", self.vat_laag, "1.50")
        taart = self._b2b_product("Taart", self.vat_hoog, "12.40")
        order = self._order(
            self.zakelijk,
            [
                OrderLineInput(product_id=brood.pk, quantity=10),
                OrderLineInput(product_id=taart.pk, quantity=2),
            ],
            self.wholesale,
        )
        order.refresh_from_db()
        lines = {d["product_name"]: d for d in _build_order_lines(order)}
        self.assertEqual(lines["Brood"]["unit_price"], "1,50")
        self.assertEqual(lines["Brood"]["line_total"], "15,00")
        self.assertEqual(lines["Taart"]["unit_price"], "12,40")
        self.assertEqual(lines["Taart"]["line_total"], "24,80")
        for data in lines.values():
            self.assertUnitTimesQtyIsTotal(data)
        # Regels tellen op tot het subtotaal (excl) in het totaalblok van de mail.
        self.assertEqual(sum(_eur(d["line_total"]) for d in lines.values()), order.total_excl_vat)

    def test_zakelijke_vrije_regel(self) -> None:
        order = self._order(
            self.zakelijk,
            [
                OrderLineInput(
                    free_amount=Decimal("5.00"),
                    incl_vat=False,
                    quantity=3,
                    vat_category_id=self.vat_hoog.pk,
                    description="Bezorgtoeslag",
                )
            ],
            self.wholesale,
        )
        data = _build_order_lines(order)[0]
        self.assertEqual(data["unit_price"], "5,00")
        self.assertEqual(data["line_total"], "15,00")

    def test_querybudget_vast_ongeacht_aantal_regels(self) -> None:
        # Zakelijk: de btw-stand valt terug op de prijscategorie van de klant.
        # Dat is hooguit een vaste extra lookup per mail, nooit een query per regel.
        brood = self._b2b_product("Brood", self.vat_laag, "1.50")

        def count(n: int) -> int:
            order = self._order(
                self.zakelijk,
                [OrderLineInput(product_id=brood.pk, quantity=1) for _ in range(n)],
                self.wholesale,
            )
            order = Order.objects.get(pk=order.pk)
            with CaptureQueriesContext(connection) as ctx:
                _build_order_lines(order)
            return len(ctx)

        een, vijf = count(1), count(5)
        self.assertEqual(een, vijf)
        self.assertLessEqual(vijf, 3)
