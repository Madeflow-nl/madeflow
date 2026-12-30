"""Tests voor de ``ledger_vat_breakdown``-snapshot op DailyRevenue.

Invariant: per btw-tarief sluiten de grondslag en de btw van de regels per grootboek
exact op ``vat_breakdown``, op elk schrijfpad (aanmaak, herberekening, correcties).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.utils import timezone

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import DailyRevenue, Order, OrderLine, PickupLocation
from orders.services.daily_revenue import format_ledger_vat_breakdown, generate_daily_revenue
from orders.services.daily_revenue_correction import (
    create_daily_revenue_plus_correction,
    fill_missing_ledger_vat_breakdown,
    handle_order_cancellation_for_daily_revenue,
    handle_order_lines_added_for_daily_revenue,
)
from products.models import Product, ProductCategory, VatCategory

NINE = Decimal("0.0900")
TWENTYONE = Decimal("0.2100")


def _sums(rows: list[dict[str, str]]) -> dict[Decimal, tuple[Decimal, Decimal]]:
    out: dict[Decimal, tuple[Decimal, Decimal]] = {}
    for row in rows:
        rate = Decimal(row["rate"])
        base, amount = out.get(rate, (Decimal("0.00"), Decimal("0.00")))
        out[rate] = (base + Decimal(row["base"]), amount + Decimal(row["amount"]))
    return out


class _LedgerVatBase(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.target_date = date(2026, 3, 15)
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop"
        )
        self.vat_hoog, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="hoog", defaults={"name": "Hoog", "rate": TWENTYONE}
        )
        self.brood = self._product("Brood", "8001", self.vat_laag)
        self.koek = self._product("Koek", "0000", self.vat_laag)
        self.servet = self._product("Servet", "8002", self.vat_hoog)

    def _product(self, name: str, ledger: str, vat: VatCategory) -> Product:
        product = Product.objects.create(tenant=self.tenant, name=name, vat_category=vat)
        category = ProductCategory.objects.create(
            tenant=self.tenant, name=name, ledger_category=ledger
        )
        product.categories.add(category)
        return product

    def _order(
        self, lines: list[tuple[Product, str, Decimal]], tenant: Tenant | None = None
    ) -> Order:
        tenant = tenant or self.tenant
        order_dt = timezone.make_aware(datetime.combine(self.target_date, datetime.min.time()))
        order = Order.objects.create(
            tenant=tenant,
            customer=self.customer,
            status="completed",
            order_date=order_dt,
            completed_at=order_dt,
            pickup_date=self.target_date,
            pickup_location=self.location,
            total=Decimal("0.00"),
            total_tax=Decimal("0.00"),
            payment_method="mollie",
        )
        for product, excl, rate in lines:
            self._line(order, product, Decimal(excl), rate)
        return order

    def _line(self, order: Order, product: Product, excl: Decimal, rate: Decimal) -> OrderLine:
        return OrderLine.objects.create(
            order=order,
            product=product,
            quantity=1,
            unit_price=excl,
            total_price=excl,
            total_tax=(excl * rate).quantize(Decimal("0.01")),
            tax_rate=rate,
        )

    def _mixed_day(self) -> DailyRevenue:
        self._order(
            [
                (self.brood, "3.33", NINE),
                (self.koek, "1.11", NINE),
                (self.servet, "5.00", TWENTYONE),
            ]
        )
        self._order([(self.brood, "2.22", NINE), (self.koek, "0.57", NINE)])
        results = generate_daily_revenue(self.tenant, self.target_date)
        self.assertEqual(len(results), 1)
        return results[0]

    def _assert_closes(self, dr: DailyRevenue) -> None:
        expected = {
            Decimal(v["rate"]): (Decimal(v["base"]), Decimal(v["amount"])) for v in dr.vat_breakdown
        }
        self.assertTrue(dr.ledger_vat_breakdown)
        self.assertEqual(_sums(dr.ledger_vat_breakdown), expected)


class LedgerVatBreakdownTests(_LedgerVatBase):
    def test_new_day_closes_per_rate_over_ledgers(self) -> None:
        dr = self._mixed_day()
        self._assert_closes(dr)
        ledgers = {
            (row["ledger_category"], Decimal(row["rate"])) for row in dr.ledger_vat_breakdown
        }
        self.assertEqual(ledgers, {("8001", NINE), ("0000", NINE), ("8002", TWENTYONE)})

    def test_existing_breakdowns_unchanged(self) -> None:
        dr = self._mixed_day()
        by_cat = {row["ledger_category"]: Decimal(row["excl_vat"]) for row in dr.category_breakdown}
        self.assertEqual(
            by_cat, {"8001": Decimal("5.55"), "0000": Decimal("1.68"), "8002": Decimal("5.00")}
        )
        self.assertEqual(sum(Decimal(p["amount"]) for p in dr.payment_breakdown), dr.total_incl_vat)

    def test_export_contains_ledger_vat_breakdown(self) -> None:
        dr = self._mixed_day()
        self.assertEqual(dr.to_export_dict()["ledger_vat_breakdown"], dr.ledger_vat_breakdown)

    def test_recalculation_before_sync_rebuilds(self) -> None:
        dr = self._mixed_day()
        order = Order.objects.filter(daily_revenue=dr).order_by("pk").first()
        assert order is not None
        handle_order_cancellation_for_daily_revenue(order)
        dr.refresh_from_db()
        self._assert_closes(dr)
        self.assertNotIn("8002", {row["ledger_category"] for row in dr.ledger_vat_breakdown})

    def test_cancellation_after_sync_gives_negative_closing_correction(self) -> None:
        dr = self._mixed_day()
        DailyRevenue.objects.filter(pk=dr.pk).update(accounting_sync_status="synced")
        order = Order.objects.filter(daily_revenue=dr).order_by("pk").first()
        assert order is not None
        order.refresh_from_db()
        correction = handle_order_cancellation_for_daily_revenue(order)
        assert correction is not None
        self._assert_closes(correction)
        self.assertTrue(all(Decimal(row["base"]) < 0 for row in correction.ledger_vat_breakdown))
        # Eigen boekdatum (ADR-0014): de dag van de correctie, niet de omzetdag.
        self.assertEqual(correction.booking_date, date(2026, 5, 6))
        self.assertEqual(correction.date, self.target_date)

    def test_plus_correction_is_filled_and_closes(self) -> None:
        dr = self._mixed_day()
        DailyRevenue.objects.filter(pk=dr.pk).update(accounting_sync_status="synced")
        dr.refresh_from_db()
        late = self._order([(self.brood, "4.44", NINE)])
        correction = create_daily_revenue_plus_correction(dr, [late])
        self._assert_closes(correction)

    def test_upsell_correction_is_filled_and_closes(self) -> None:
        dr = self._mixed_day()
        DailyRevenue.objects.filter(pk=dr.pk).update(accounting_sync_status="synced")
        order = Order.objects.filter(daily_revenue=dr).order_by("pk").first()
        assert order is not None
        order.refresh_from_db()
        added = self._line(order, self.koek, Decimal("2.00"), NINE)
        correction = handle_order_lines_added_for_daily_revenue(order, [added])
        assert correction is not None
        self._assert_closes(correction)


class FormatLedgerVatBreakdownTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()

    def test_sign_minus_one_negates_and_closes(self) -> None:
        category_agg = {
            "8001": {"base_by_rate": {"0.0900": Decimal("2.00")}},
            "0000": {"base_by_rate": {"0.0900": Decimal("1.00")}},
        }
        rows = format_ledger_vat_breakdown(
            category_agg,
            {"0.0900": Decimal("3.00")},
            {"0.0900": Decimal("0.27")},
            sign=Decimal("-1"),
        )
        self.assertEqual(_sums(rows), {NINE: (Decimal("-3.00"), Decimal("-0.27"))})
        self.assertEqual([row["ledger_category"] for row in rows], ["0000", "8001"])


class FillMissingLedgerVatBreakdownTests(_LedgerVatBase):
    def test_fills_empty_pending_record(self) -> None:
        dr = self._mixed_day()
        expected = dr.ledger_vat_breakdown
        DailyRevenue.objects.filter(pk=dr.pk).update(ledger_vat_breakdown=[])
        dr.refresh_from_db()
        self.assertTrue(fill_missing_ledger_vat_breakdown(dr))
        dr.refresh_from_db()
        self.assertEqual(dr.ledger_vat_breakdown, expected)

    def test_never_touches_synced_record(self) -> None:
        dr = self._mixed_day()
        DailyRevenue.objects.filter(pk=dr.pk).update(
            ledger_vat_breakdown=[], accounting_sync_status="synced"
        )
        dr.refresh_from_db()
        self.assertFalse(fill_missing_ledger_vat_breakdown(dr))
        dr.refresh_from_db()
        self.assertEqual(dr.ledger_vat_breakdown, [])

    def test_never_touches_correction_record(self) -> None:
        dr = self._mixed_day()
        DailyRevenue.objects.filter(pk=dr.pk).update(ledger_vat_breakdown=[], is_correction=True)
        dr.refresh_from_db()
        self.assertFalse(fill_missing_ledger_vat_breakdown(dr))

    def test_other_tenant_orders_do_not_leak(self) -> None:
        dr = self._mixed_day()
        expected = dr.ledger_vat_breakdown
        other = Tenant.objects.create(name="Andere bakker", slug="andere-bakker")
        foreign = self._order([(self.servet, "99.00", TWENTYONE)], tenant=other)
        Order.objects.filter(pk=foreign.pk).update(daily_revenue=dr)
        DailyRevenue.objects.filter(pk=dr.pk).update(ledger_vat_breakdown=[])
        dr.refresh_from_db()
        fill_missing_ledger_vat_breakdown(dr)
        dr.refresh_from_db()
        self.assertEqual(dr.ledger_vat_breakdown, expected)
