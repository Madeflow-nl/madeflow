"""Actiekorting: eurobedrag per soort, verdeeld over de productregels en bevroren in het regeltotaal."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from unittest.mock import patch

from django.db import transaction
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine
from orders.services.invoice_service import _build_line_items_snapshot
from pricing.vat import percentage_of, sats_to_eur, vat_on_excl
from products.models import PriceCategory, Product, VatCategory
from promotions.models import PromoCode
from promotions.services.discount import (
    apply_discount_to_lines,
    discount_eur,
    discountable_subtotal_incl,
    is_discountable,
)
from promotions.services.redemption import PromoError

CENTS = Decimal("0.01")


class PricingHelperTests(MadeFlowTestCase):
    def test_percentage_and_sats_round_half_up_on_cents(self) -> None:
        self.assertEqual(percentage_of(Decimal("37.40"), Decimal("5")), Decimal("1.87"))
        self.assertEqual(percentage_of(Decimal("0.10"), Decimal("5")), Decimal("0.01"))
        # 2100 x 89.123,45 / 1e8 = 1,8715...
        self.assertEqual(sats_to_eur(2100, Decimal("89123.45")), Decimal("1.87"))
        self.assertEqual(sats_to_eur(1, Decimal("50000")), Decimal("0.00"))
        self.assertEqual(vat_on_excl(Decimal("10.05"), Decimal("0.09")), Decimal("0.90"))


class DiscountEurTests(MadeFlowTestCase):
    def promo(self, kind: str, **fields: object) -> PromoCode:
        return PromoCode(tenant=self.tenant, code="NODERUNNERS", kind=kind, **fields)

    def test_amount_per_kind(self) -> None:
        subtotal = Decimal("37.40")
        eur = self.promo(PromoCode.KIND_EUR, discount_amount=Decimal("2.10"))
        pct = self.promo(PromoCode.KIND_PCT, discount_percentage=Decimal("5"))
        sats = self.promo(PromoCode.KIND_SATS, discount_sats=2100)
        self.assertEqual(discount_eur(eur, subtotal), Decimal("2.10"))
        self.assertEqual(discount_eur(pct, subtotal), Decimal("1.87"))
        self.assertEqual(discount_eur(sats, subtotal, Decimal("89123.45")), Decimal("1.87"))

    def test_never_more_than_the_products(self) -> None:
        eur = self.promo(PromoCode.KIND_EUR, discount_amount=Decimal("50"))
        sats = self.promo(PromoCode.KIND_SATS, discount_sats=100_000_000)
        self.assertEqual(discount_eur(eur, Decimal("37.40")), Decimal("37.40"))
        self.assertEqual(discount_eur(sats, Decimal("3.00"), Decimal("89000")), Decimal("3.00"))
        self.assertEqual(discount_eur(eur, Decimal("0")), Decimal("0"))

    def test_sats_without_rate_is_refused(self) -> None:
        sats = self.promo(PromoCode.KIND_SATS, discount_sats=2100)
        with self.assertRaises(PromoError) as ctx:
            discount_eur(sats, Decimal("37.40"), None)
        self.assertIn("Bitcoin-korting is nu niet beschikbaar", ctx.exception.message)

    def test_gift_code_has_no_discount(self) -> None:
        with self.assertRaises(ValueError):
            discount_eur(self.promo(PromoCode.KIND_PRODUCT), Decimal("37.40"))


class ApplyDiscountTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vat_hoog, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="hoog", defaults={"name": "Hoog", "rate": Decimal("0.21")}
        )
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        self.wijn = Product.objects.create(
            tenant=self.tenant, name="Glühwein", vat_category=self.vat_hoog
        )
        self.verzending = Product.objects.create(
            tenant=self.tenant, name="Verzending", vat_category=self.vat_laag, is_shipping_fee=True
        )
        self.order = Order.objects.create(
            tenant=self.tenant, customer=self.customer, order_date=timezone.now(), total=0
        )

    def line(self, product: Product, qty: int, unit_incl: str, rate: str) -> OrderLine:
        """Een incl-regel zoals de webshop hem schrijft (stukprijs incl, btw uit het totaal)."""
        unit = Decimal(unit_incl)
        tax_rate = Decimal(rate)
        incl = unit * qty
        tax = (incl * tax_rate / (1 + tax_rate)).quantize(CENTS)
        return OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=qty,
            unit_price=(unit / (1 + tax_rate)).quantize(Decimal("0.000001")),
            unit_price_incl=unit,
            total_price=incl - tax,
            total_tax=tax,
            tax_rate=tax_rate,
        )

    def b2b_line(self, product: Product, qty: int, unit_excl: str, rate: str) -> OrderLine:
        unit = Decimal(unit_excl)
        total = unit * qty
        return OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=qty,
            unit_price=unit,
            total_price=total,
            total_tax=(total * Decimal(rate)).quantize(CENTS, rounding=ROUND_HALF_UP),
            tax_rate=Decimal(rate),
        )

    def incl(self, line: OrderLine) -> Decimal:
        line.refresh_from_db()
        return line.total_price + (line.total_tax or Decimal("0"))

    def test_mixed_rates_incl_stand_closes_on_the_cent(self) -> None:
        brood = self.line(self.brood, 5, "5.00", "0.09")
        wijn = self.line(self.wijn, 2, "6.20", "0.21")
        shipping = self.line(self.verzending, 1, "4.95", "0.09")
        self.order.recalculate_totals()
        before = self.order.total
        self.assertEqual(before, Decimal("42.35"))

        applied = apply_discount_to_lines(self.order, Decimal("1.87"))

        self.assertEqual(applied, Decimal("1.87"))
        for line in (brood, wijn, shipping):
            line.refresh_from_db()
        self.assertEqual(brood.promo_discount + wijn.promo_discount, Decimal("1.87"))
        self.assertEqual(shipping.promo_discount, Decimal("0"))
        self.assertEqual(self.incl(shipping), Decimal("4.95"))
        self.assertEqual(
            (brood.unit_price_incl, wijn.unit_price_incl), (Decimal("5.00"), Decimal("6.20"))
        )
        for line in (brood, wijn):
            self.assertEqual(line.display_total_incl_vat, self.incl(line))
        self.order.recalculate_totals()
        self.assertEqual(self.order.total, before - Decimal("1.87"))
        snapshot = _build_line_items_snapshot([self.order])
        invoice_total = sum(
            (Decimal(item["line_total"]) + Decimal(item["line_tax"]) for item in snapshot),
            Decimal("0"),
        )
        self.assertEqual(invoice_total, self.order.total)

    def test_three_loaves_keep_their_unit_price(self) -> None:
        brood = self.line(self.brood, 3, "5.00", "0.09")
        apply_discount_to_lines(self.order, Decimal("1.87"))
        brood.refresh_from_db()
        self.assertEqual(brood.unit_price_incl, Decimal("5.00"))
        self.assertEqual(self.incl(brood), Decimal("13.13"))
        self.assertEqual(brood.display_total_incl_vat, Decimal("13.13"))
        self.assertEqual(brood.total_tax, Decimal("1.08"))

    def test_discount_larger_than_products_is_capped(self) -> None:
        brood = self.line(self.brood, 1, "3.00", "0.09")
        self.line(self.verzending, 1, "4.95", "0.09")
        applied = apply_discount_to_lines(self.order, Decimal("10.00"))
        self.assertEqual(applied, Decimal("3.00"))
        brood.refresh_from_db()
        self.assertEqual((brood.total_price, brood.total_tax), (Decimal("0.00"), Decimal("0.00")))
        self.order.recalculate_totals()
        self.assertEqual(self.order.total, Decimal("4.95"))

    def test_discountable_lines_and_subtotal(self) -> None:
        brood = self.line(self.brood, 2, "5.00", "0.09")
        wijn = self.line(self.wijn, 1, "6.20", "0.21")
        shipping = self.line(self.verzending, 1, "4.95", "0.09")
        gift = self.line(self.brood, 1, "0.00", "0.09")
        self.assertEqual(
            [is_discountable(line) for line in (brood, wijn, shipping, gift)],
            [True, True, False, False],
        )
        self.assertEqual(
            discountable_subtotal_incl([brood, wijn, shipping, gift]), Decimal("16.20")
        )

    def test_only_shipping_or_free_lines_get_nothing(self) -> None:
        self.line(self.verzending, 1, "4.95", "0.09")
        self.line(self.brood, 1, "0.00", "0.09")
        self.assertEqual(apply_discount_to_lines(self.order, Decimal("2.10")), Decimal("0"))
        self.assertFalse(OrderLine.objects.filter(order=self.order, promo_discount__gt=0).exists())

    def test_excl_stand_lowers_the_base_and_derives_vat(self) -> None:
        b2b = PriceCategory.objects.create(
            tenant=self.tenant, slug="zakelijk", name="Zakelijk", display_incl_vat=False
        )
        self.customer.price_category = b2b
        self.customer.save(update_fields=["price_category"])
        brood = self.b2b_line(self.brood, 10, "2.50", "0.09")
        wijn = self.b2b_line(self.wijn, 1, "8.00", "0.21")
        self.order.recalculate_totals()
        before = self.order.total
        applied = apply_discount_to_lines(self.order, Decimal("5.00"))
        for line in (brood, wijn):
            line.refresh_from_db()
            self.assertGreaterEqual(line.total_price, Decimal("0"))
            self.assertEqual(
                line.total_tax, vat_on_excl(line.total_price, line.tax_rate or Decimal("0"))
            )
            self.assertLess(line.total_price, line.unit_price * line.quantity)
        self.assertEqual(brood.promo_discount + wijn.promo_discount, applied)
        self.assertLessEqual(abs(applied - Decimal("5.00")), Decimal("0.02"))
        self.order.recalculate_totals()
        self.assertLessEqual(abs(before - self.order.total - applied), Decimal("0.02"))

    def test_other_orders_are_untouched(self) -> None:
        self.line(self.brood, 1, "5.00", "0.09")
        other = Order.objects.create(
            tenant=self.tenant, customer=self.customer, order_date=timezone.now(), total=0
        )
        foreign = OrderLine.objects.create(
            order=other,
            product=self.brood,
            quantity=1,
            unit_price=Decimal("4.59"),
            unit_price_incl=Decimal("5.00"),
            total_price=Decimal("4.59"),
            total_tax=Decimal("0.41"),
            tax_rate=Decimal("0.09"),
        )
        apply_discount_to_lines(self.order, Decimal("1.00"))
        foreign.refresh_from_db()
        self.assertEqual(foreign.promo_discount, Decimal("0"))
        self.assertEqual(foreign.total_price, Decimal("4.59"))

    def test_refuses_outside_a_transaction(self) -> None:
        with (
            patch.object(transaction, "get_connection") as conn,
            self.assertRaises(RuntimeError),
        ):
            conn.return_value.in_atomic_block = False
            apply_discount_to_lines(self.order, Decimal("1.00"))

    def test_query_budget(self) -> None:
        self.line(self.brood, 1, "5.00", "0.09")
        self.line(self.wijn, 1, "6.20", "0.21")
        self.order = Order.objects.select_related("customer__price_category").get(pk=self.order.pk)
        # 1 select (regels met product en btw-categorie) + 1 update per regel.
        with self.assertNumQueries(3):
            apply_discount_to_lines(self.order, Decimal("1.00"))
