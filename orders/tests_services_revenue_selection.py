"""Tests: de dagomzet volgt de betaling, ook als de bestelling "niet betaald" heet.

Aanleiding: 26 bestellingen bij een bakkerij waren ingevoerd als "niet betaald",
daarna met de pinterminal of iDEAL betaald, en kwamen in geen dagomzet terecht.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.constants import (
    COUNTER_REVENUE_METHODS,
    ONLINE_REVENUE_METHODS,
    REVENUE_PAYMENT_METHODS,
)
from core.test_base import MadeFlowTestCase
from orders.models import Invoice, Order, OrderLine, PickupLocation
from orders.services.daily_revenue import generate_daily_revenue, genereer_nakomers
from orders.services.integrity import _check_orphan_order
from orders.services.revenue_selection import completion_day_q, online_q, with_paid_flag
from payments.models import Payment
from products.models import Product

DAG = date(2026, 3, 15)


class RevenueSelectionTestCase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij Centrum", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Volkoren", is_active=True, vat_category=self.vat_laag
        )

    def _order(self, payment_method: str, **extra: Any) -> Order:
        moment = timezone.make_aware(datetime.combine(DAG, datetime.min.time()))
        fields: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "completed",
            "order_date": moment - timedelta(days=2),
            "completed_at": moment,
            "pickup_date": DAG,
            "pickup_location": self.location,
            "total": Decimal("7.63"),
            "total_tax": Decimal("0.63"),
            "payment_method": payment_method,
        }
        order = Order.objects.create(**(fields | extra))
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("3.50"),
            total_price=Decimal("7.00"),
            total_tax=Decimal("0.63"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def _pay(self, order: Order, method: str = "pointofsale", **extra: Any) -> Payment:
        fields: dict[str, Any] = {
            "order": order,
            "status": "paid",
            "amount": order.total,
            "method": method,
            "paid_at": timezone.now(),
        }
        return Payment.objects.create(**(fields | extra))

    def _booked(self) -> list[int]:
        generate_daily_revenue(self.tenant, DAG)
        return list(Order.objects.filter(daily_revenue__isnull=False).values_list("pk", flat=True))


class PaidAfterEntryTests(RevenueSelectionTestCase):
    def test_niet_betaald_met_pin_komt_in_de_dagomzet_van_de_afronddag(self) -> None:
        order = self._order("not_paid")
        self._pay(order, "pointofsale")
        self.assertEqual(self._booked(), [order.pk])

    def test_elke_gemeten_vorm_telt(self) -> None:
        for betaalwijze, methode in (
            ("not_paid", "ideal"),
            ("not_paid", "mollie"),
            ("", "pointofsale"),
        ):
            with self.subTest(betaalwijze=betaalwijze, methode=methode):
                order = self._order(betaalwijze)
                self._pay(order, methode)
                self.assertIn(order.pk, self._booked())

    def test_pin_op_niet_betaald_boekt_op_de_mollie_rekening(self) -> None:
        self._pay(self._order("not_paid"), "pointofsale")
        (dagomzet,) = generate_daily_revenue(self.tenant, DAG)
        self.assertEqual(dagomzet.payment_breakdown, [{"method": "mollie", "amount": "7.63"}])
        self.assertEqual(dagomzet.total_incl_vat, Decimal("7.63"))

    def test_zonder_betaling_blijft_niet_betaald_buiten(self) -> None:
        self._order("not_paid")
        self._pay(self._order("not_paid"), status="pending")
        self._pay(self._order("not_paid"), purpose=Payment.PURPOSE_MODIFICATION)
        self.assertEqual(self._booked(), [])

    def test_op_rekening_met_betaling_blijft_buiten(self) -> None:
        self._pay(self._order("on_account"))
        self.assertEqual(self._booked(), [])

    def test_niet_afgerond_en_gefactureerd_blijven_buiten(self) -> None:
        self._pay(self._order("not_paid", status="processing", completed_at=None))
        factuur = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="T-1",
            invoice_date=DAG,
            due_date=DAG,
            total_excl_vat=Decimal("7.00"),
            total_vat=Decimal("0.63"),
            total_incl_vat=Decimal("7.63"),
        )
        self._pay(self._order("not_paid", invoice=factuur))
        self.assertEqual(self._booked(), [])

    def test_kind_van_betaalde_splitsing_blijft_buiten(self) -> None:
        self._pay(self._order("not_paid", paid_via_split_parent=True))
        self.assertEqual(self._booked(), [])

    def test_twee_keer_genereren_telt_een_keer(self) -> None:
        order = self._order("not_paid")
        self._pay(order)
        self._booked()
        generate_daily_revenue(self.tenant, DAG)
        self.assertEqual(Order.objects.filter(daily_revenue__isnull=False).count(), 1)
        order.refresh_from_db()
        self.assertEqual(order.daily_revenue.total_incl_vat, Decimal("7.63"))  # type: ignore[union-attr]

    def test_nakomer_wordt_alsnog_opgepakt(self) -> None:
        order = self._order("not_paid")
        self._pay(order)
        genereer_nakomers(self.tenant, DAG + timedelta(days=3))
        order.refresh_from_db()
        self.assertIsNotNone(order.daily_revenue)


class OrphanCheckTests(RevenueSelectionTestCase):
    def test_wees_controle_ziet_betaald_zonder_dagomzet(self) -> None:
        self._pay(self._order("not_paid"))
        self._order("not_paid")
        result = _check_orphan_order(self.tenant)
        self.assertEqual(result["detail_count"], 1)
        self.assertEqual(result["status"], "fail")

    def test_wees_controle_kent_bitcoin(self) -> None:
        self._order("bitcoin", status="processing", completed_at=None)
        self.assertEqual(_check_orphan_order(self.tenant)["detail_count"], 1)

    def test_afgeronde_interne_bestelling_is_geen_wees(self) -> None:
        # Eigen verkooppunt: cod van nul euro, afgerond door de nachtrun. Nooit omzet,
        # dus ook nooit "niet verantwoord" (zelfde selectie als de dagomzet).
        self._order("cod", created_via="intern", total=Decimal("0.00"), total_tax=Decimal("0.00"))
        result = _check_orphan_order(self.tenant)
        self.assertEqual((result["detail_count"], result["status"]), (0, "ok"))
        self.assertEqual(self._booked(), [])


class SharedRuleTests(RevenueSelectionTestCase):
    def test_lijsten_dekken_precies_de_omzet_betaalwijzen(self) -> None:
        self.assertEqual(
            set(ONLINE_REVENUE_METHODS) | set(COUNTER_REVENUE_METHODS), set(REVENUE_PAYMENT_METHODS)
        )
        self.assertFalse(set(ONLINE_REVENUE_METHODS) & set(COUNTER_REVENUE_METHODS))

    def test_een_bestelling_past_nooit_op_beide_paden(self) -> None:
        for methode in (*REVENUE_PAYMENT_METHODS, "not_paid", "", "on_account"):
            self._pay(self._order(methode))
        orders = with_paid_flag(Order.objects.filter(tenant=self.tenant))
        beide = orders.filter(online_q()).filter(completion_day_q())
        self.assertFalse(beide.exists())
        # Elke omzet-betaalwijze, plus "not_paid" en "" die achteraf betaald zijn; nooit op rekening.
        verwacht = len(REVENUE_PAYMENT_METHODS) + 2
        self.assertEqual(orders.filter(online_q() | completion_day_q()).count(), verwacht)
