"""Service-tests voor de cashier-regel-wijziging op een afhaal-order (COMMIT_3).

``update_pickup_order_lines`` hergebruikt ``OrderEditService.update_order_lines``
fail-closed: tenant-scoped afhaal-order, minstens 1 regel, line_ids horen bij de
order, en de service weigert een niet-bewerkbare order. Geld-afhandeling is
COMMIT_4; hier alleen de regel-mutatie + de gates.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import uuid4

from django.utils import timezone

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from kassa.services.afhaal_edit import (
    AfhaalEditError,
    _serialize_lines,
    record_pickup_cash_refund,
    update_pickup_order_lines,
)
from orders.models import DailyRevenue, Order, OrderLine, PickupLocation
from orders.services.daily_revenue import generate_daily_revenue
from orders.services.order_edit import OrderEditNotAllowed
from orders.services.order_edit_revenue import line_deltas
from payments.models import Payment, Refund
from products.models import Product


def _pickup_order(tenant: Any, customer: Any, *, status: str = "ready_pickup") -> Order:
    return Order.objects.create(
        tenant=tenant,
        customer=customer,
        status=status,
        order_date=timezone.now(),
        pickup_date=timezone.localdate(),
        fulfilment_type="pickup",
        payment_method="cod",
        total=Decimal("0.00"),
    )


def _line(order: Order, product: Product, *, quantity: int, unit_price_incl: str) -> OrderLine:
    incl = Decimal(unit_price_incl)
    return OrderLine.objects.create(
        order=order,
        product=product,
        quantity=quantity,
        unit_price=incl,
        unit_price_incl=incl,
        total_price=incl * quantity,
        total_tax=Decimal("0.00"),
        tax_rate=Decimal("0.09"),
    )


class PickupEditServiceTests(MadeFlowTestCase):
    """De wrapper hergebruikt OrderEditService.update_order_lines, fail-closed."""

    def setUp(self) -> None:
        super().setUp()
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        self.taart = Product.objects.create(
            tenant=self.tenant, name="Taart", vat_category=self.vat_laag
        )
        self.order = _pickup_order(self.tenant, self.customer)
        self.l_brood = _line(self.order, self.brood, quantity=2, unit_price_incl="3.00")
        self.l_taart = _line(self.order, self.taart, quantity=1, unit_price_incl="20.00")

    def _edit(self, lines: list[dict[str, int]]) -> dict[str, Any]:
        return update_pickup_order_lines(
            tenant=self.tenant, order_id=self.order.id, lines=lines, actor=self.user
        )

    def test_lower_quantity(self) -> None:
        result = self._edit(
            [
                {"line_id": self.l_brood.id, "quantity": 1},
                {"line_id": self.l_taart.id, "quantity": 1},
            ]
        )
        self.l_brood.refresh_from_db()
        self.assertEqual(self.l_brood.quantity, 1)
        self.assertEqual(len(result["lines"]), 2)
        # id meegestuurd zodat de frontend (COMMIT_5) de regel kan blijven editen.
        self.assertTrue(all(isinstance(ln["id"], int) for ln in result["lines"]))

    def test_remove_line_by_omitting(self) -> None:
        # Alleen brood meesturen -> taart wordt verwijderd (replace-semantiek).
        self._edit([{"line_id": self.l_brood.id, "quantity": 2}])
        self.assertEqual(self.order.lines.count(), 1)
        self.assertFalse(OrderLine.objects.filter(id=self.l_taart.id).exists())

    def test_raise_quantity(self) -> None:
        self._edit(
            [
                {"line_id": self.l_brood.id, "quantity": 5},
                {"line_id": self.l_taart.id, "quantity": 1},
            ]
        )
        self.l_brood.refresh_from_db()
        self.assertEqual(self.l_brood.quantity, 5)

    def test_empty_lines_blocked(self) -> None:
        with self.assertRaises(AfhaalEditError):
            self._edit([])
        self.assertEqual(self.order.lines.count(), 2)

    def test_unknown_line_blocked(self) -> None:
        with self.assertRaises(AfhaalEditError):
            self._edit([{"line_id": self.l_brood.id + 9999, "quantity": 1}])
        self.assertEqual(self.order.lines.count(), 2)

    def test_non_editable_status_blocked(self) -> None:
        # Fail-closed vangnet: service weigert een terminale order (ADR-0002 r2).
        self.order.status = "cancelled"
        self.order.save(update_fields=["status"])
        with self.assertRaises(OrderEditNotAllowed):
            self._edit([{"line_id": self.l_brood.id, "quantity": 1}])
        self.l_brood.refresh_from_db()
        self.assertEqual(self.l_brood.quantity, 2)


def _prepaid_lowered_order(tenant: Any, customer: Any, *, total: str, paid: str) -> Order:
    """Order alsof online `paid` vooruitbetaald en daarna naar `total` verlaagd."""
    order = Order.objects.create(
        tenant=tenant,
        customer=customer,
        status="ready_pickup",
        order_date=timezone.now(),
        pickup_date=timezone.localdate(),
        fulfilment_type="pickup",
        payment_method="mollie",
        total=Decimal(total),
    )
    Payment.objects.create(
        order=order,
        method="mollie",
        amount=Decimal(paid),
        status="paid",
        paid_at=timezone.now(),
    )
    return order


class LineDeltasTests(MadeFlowTestCase):
    """`line_deltas` levert signed verschillen; het contract van de dagomzet-correctie.

    Gedeeld met het tafelplan, dat dezelfde regel-engine gebruikt. Geeft een
    aanroeper hier de voor-stand in plaats van het verschil, dan boekt de
    correctie de hele bestelling nog een keer.
    """

    def setUp(self) -> None:
        super().setUp()
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        self.taart = Product.objects.create(
            tenant=self.tenant, name="Taart", vat_category=self.vat_laag
        )
        self.order = _pickup_order(self.tenant, self.customer)

    def test_verhoogd_verlaagd_en_verwijderd(self) -> None:
        blijft = _line(self.order, self.brood, quantity=2, unit_price_incl="3.00")
        weg = _line(self.order, self.taart, quantity=1, unit_price_incl="20.00")
        voor = list(self.order.lines.all())

        blijft.quantity = 5
        blijft.total_price = Decimal("15.00")
        blijft.total_tax = Decimal("1.35")
        blijft.save(update_fields=["quantity", "total_price", "total_tax"])
        weg.delete()

        deltas = line_deltas(voor, self.order)

        per_product = {d.product_id: d for d in deltas}
        # Drie stuks erbij op het brood, niet vijf.
        self.assertEqual(per_product[self.brood.pk].quantity, 3)
        # De verwijderde regel komt volledig negatief terug.
        self.assertEqual(per_product[self.taart.pk].quantity, -1)
        self.assertLess(per_product[self.taart.pk].total_price, Decimal("0"))

    def test_ongewijzigde_regel_levert_geen_delta(self) -> None:
        _line(self.order, self.brood, quantity=2, unit_price_incl="3.00")
        voor = list(self.order.lines.all())

        self.assertEqual(line_deltas(voor, self.order), [])


class PickupCashRefundServiceTests(MadeFlowTestCase):
    """COMMIT_4: contant terug bij een verlaagde, vooruitbetaalde order. Rode kern."""

    def setUp(self) -> None:
        super().setUp()
        # Online € 10 vooruitbetaald, aan de balie verlaagd naar € 6 -> € 4 terug.
        self.order = _prepaid_lowered_order(self.tenant, self.customer, total="6.00", paid="10.00")
        self.key = uuid4()

    def _refund(self, *, expected: str, key: Any = None) -> dict[str, Any]:
        return record_pickup_cash_refund(
            tenant=self.tenant,
            order_id=self.order.id,
            expected_refund=Decimal(expected),
            idempotency_key=key or self.key,
            actor=self.user,
        )

    def _refund_count(self) -> int:
        return Refund.objects.filter(payment__order=self.order).count()

    def test_refund_due_property(self) -> None:
        self.assertEqual(self.order.refund_due, Decimal("4.00"))

    def test_records_refund_and_settles_to_zero(self) -> None:
        result = self._refund(expected="4.00")
        self.assertEqual(result["terug_saldo"], "0.00")
        self.assertEqual(self._refund_count(), 1)
        self.order.refresh_from_db()
        self.assertEqual(self.order.refund_due, Decimal("0.00"))
        self.assertEqual(self.order.amount_refunded, Decimal("4.00"))

    def test_double_tap_idempotent(self) -> None:
        self._refund(expected="4.00")
        self._refund(expected="4.00")  # zelfde key -> geen tweede Refund
        self.assertEqual(self._refund_count(), 1)

    def test_mismatch_blocked(self) -> None:
        with self.assertRaises(AfhaalEditError):
            self._refund(expected="3.00")
        self.assertEqual(self._refund_count(), 0)

    def test_teruggave_schuift_van_de_tussenrekening_naar_de_kas(self) -> None:
        terug = self.order.refund_due
        record_pickup_cash_refund(
            tenant=self.tenant,
            order_id=self.order.id,
            expected_refund=terug,
            idempotency_key=uuid4(),
            actor=self.user,
        )

        [rij] = DailyRevenue.objects.filter(tenant=self.tenant)
        self.assertEqual(
            {p["method"]: Decimal(p["amount"]) for p in rij.payment_breakdown},
            {"mollie": terug, "contant": -terug},
        )

    def test_no_refund_due_blocked(self) -> None:
        # Totaal == betaald: niets terug te geven.
        order = _prepaid_lowered_order(self.tenant, self.customer, total="10.00", paid="10.00")
        with self.assertRaises(AfhaalEditError):
            record_pickup_cash_refund(
                tenant=self.tenant,
                order_id=order.id,
                expected_refund=Decimal("0.01"),
                idempotency_key=uuid4(),
                actor=self.user,
            )

    def test_unpaid_order_has_no_refund_due(self) -> None:
        # Onbetaalde (cod) order verlaagd -> positief saldo, geen terug-kant.
        cod = _pickup_order(self.tenant, self.customer)
        cod.total = Decimal("6.00")
        cod.save(update_fields=["total"])
        self.assertEqual(cod.refund_due, Decimal("0.00"))


class PickupEditTenantIsolationTests(TwoTenantTestCase):
    """Een cashier-tenant kan geen order van een andere tenant wijzigen."""

    def test_other_tenant_order_not_found(self) -> None:
        other_product = Product.objects.create(tenant=self.other_tenant, name="Vreemd brood")
        other_order = _pickup_order(self.other_tenant, self.other_customer)
        other_line = _line(other_order, other_product, quantity=2, unit_price_incl="3.00")

        with self.assertRaises(AfhaalEditError):
            update_pickup_order_lines(
                tenant=self.tenant,
                order_id=other_order.id,
                lines=[{"line_id": other_line.id, "quantity": 1}],
                actor=self.user,
            )
        # Geen mutatie op de vreemde order.
        other_line.refresh_from_db()
        self.assertEqual(other_line.quantity, 2)


class PickupEditDailyRevenueTests(MadeFlowTestCase):
    """COMMIT_4b: dagomzet-correctie bij een verlaging aan de balie (teken-agnostisch)."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )

    def _booked_order(self) -> Order:
        """Mollie-vooruitbetaalde afhaal-order van vandaag, 1 regel (qty 2 @ 5,00 excl)."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            pickup_location=self.location,
            fulfilment_type="pickup",
            payment_method="mollie",
            total=Decimal("10.90"),
            total_tax=Decimal("0.90"),
        )
        self.line = OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            unit_price_incl=Decimal("5.45"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def _lower_to_one(self, order: Order) -> None:
        update_pickup_order_lines(
            tenant=self.tenant,
            order_id=order.id,
            lines=[{"line_id": self.line.id, "quantity": 1}],
            actor=self.user,
        )

    def test_no_daily_revenue_no_correction(self) -> None:
        # Order zit niet in een dagomzet (cod-pad / nog niet geboekt) -> no-op.
        order = self._booked_order()
        self._lower_to_one(order)
        self.assertFalse(DailyRevenue.objects.filter(tenant=self.tenant).exists())

    def test_synced_creates_negative_correction(self) -> None:
        order = self._booked_order()
        generate_daily_revenue(self.tenant, timezone.localdate())
        dr = DailyRevenue.objects.get(tenant=self.tenant, is_correction=False)
        dr.mark_synced("ext-1")

        self._lower_to_one(order)

        corr = DailyRevenue.objects.filter(
            tenant=self.tenant, is_correction=True, correction_order=order
        ).first()
        self.assertIsNotNone(corr)
        assert corr is not None  # mypy
        self.assertEqual(corr.total_excl_vat, Decimal("-5.00"))

    def test_pending_recalculates_in_place(self) -> None:
        order = self._booked_order()
        generate_daily_revenue(self.tenant, timezone.localdate())  # pending, niet gesynct

        self._lower_to_one(order)

        # Geen los correctie-record; de dagomzet zelf is herberekend (lager).
        self.assertFalse(
            DailyRevenue.objects.filter(tenant=self.tenant, is_correction=True).exists()
        )
        dr = DailyRevenue.objects.get(tenant=self.tenant, is_correction=False)
        self.assertEqual(dr.total_excl_vat, Decimal("5.00"))

    def test_no_line_change_no_correction(self) -> None:
        order = self._booked_order()
        generate_daily_revenue(self.tenant, timezone.localdate())
        DailyRevenue.objects.get(tenant=self.tenant, is_correction=False).mark_synced("ext-1")

        # Bewerken met hetzelfde aantal -> geen delta -> geen correctie.
        update_pickup_order_lines(
            tenant=self.tenant,
            order_id=order.id,
            lines=[{"line_id": self.line.id, "quantity": 2}],
            actor=self.user,
        )
        self.assertFalse(
            DailyRevenue.objects.filter(tenant=self.tenant, is_correction=True).exists()
        )


class SerializeLinesFreeLineTests(MadeFlowTestCase):
    """COMMIT_2: _serialize_lines toont line_description voor een product-loze regel."""

    def test_free_line_uses_description_and_blank_image(self) -> None:
        order = _pickup_order(self.tenant, self.customer)
        OrderLine.objects.create(
            order=order,
            product=None,
            quantity=1,
            unit_price=Decimal("2.293578"),
            unit_price_incl=Decimal("2.50"),
            total_price=Decimal("2.29"),
            total_tax=Decimal("0.21"),
            tax_rate=Decimal("0.0900"),
            line_description="Statiegeld",
            ledger_category="8001",
        )

        payload = _serialize_lines(order)

        self.assertEqual(len(payload), 1)
        self.assertEqual(payload[0]["name"], "Statiegeld")
        self.assertEqual(payload[0]["image_url"], "")
