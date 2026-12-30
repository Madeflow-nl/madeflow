"""Tests: bitcoin in de dagomzet + order-detail read-side (COMMIT_6).

Bitcoin volgt het mollie-pad (besteldag, REVENUE_STATUSES): de klant betaalt
online bij het plaatsen en de order wordt pas processing na InvoiceSettled.
Zonder deze opname zou bitcoin-omzet stil uit de dagomzet vallen terwijl de
orphan-check hem via REVENUE_PAYMENT_METHODS wel verwacht (dagomzet-gat).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.services.daily_revenue import generate_daily_revenue
from products.models import Product


class DailyRevenueBitcoinTests(MadeFlowTestCase):
    """generate_daily_revenue met bitcoin-orders."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij Centrum", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Volkoren", is_active=True, vat_category=self.vat_laag
        )
        self.target_date = date(2026, 3, 15)

    def _create_bitcoin_order(self, status: str = "processing") -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            order_date=timezone.make_aware(datetime.combine(self.target_date, datetime.min.time())),
            pickup_date=self.target_date,
            pickup_location=self.location,
            total=Decimal("7.63"),
            total_tax=Decimal("0.63"),
            payment_method="bitcoin",
        )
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

    def test_paid_bitcoin_order_lands_in_split(self) -> None:
        """Betaalde bitcoin-order boekt op de besteldag in de juiste split-sleutel."""
        self._create_bitcoin_order()
        results = generate_daily_revenue(self.tenant, self.target_date)
        self.assertEqual(len(results), 1)
        dr = results[0]
        self.assertEqual(dr.order_count, 1)
        split = {b["method"]: b["amount"] for b in dr.payment_breakdown}
        self.assertIn("bitcoin", split)
        self.assertEqual(Decimal(split["bitcoin"]), dr.total_incl_vat)

    def test_split_balances_with_mixed_methods(self) -> None:
        """sum(payment_split) == total_incl blijft exact kloppen met bitcoin erbij."""
        self._create_bitcoin_order()
        mollie = self._create_bitcoin_order()
        mollie.payment_method = "mollie"
        mollie.save(update_fields=["payment_method"])
        results = generate_daily_revenue(self.tenant, self.target_date)
        dr = results[0]
        total_split = sum(Decimal(b["amount"]) for b in dr.payment_breakdown)
        self.assertEqual(total_split, dr.total_incl_vat)

    def test_pending_bitcoin_order_not_booked(self) -> None:
        """Onbetaalde (pending) bitcoin-order telt niet mee (nog geen geld binnen)."""
        self._create_bitcoin_order(status="pending")
        self.assertEqual(generate_daily_revenue(self.tenant, self.target_date), [])

    def test_no_bitcoin_orders_identical_to_before(self) -> None:
        """Regressie: zonder bitcoin-orders is de uitkomst als voorheen (leeg hier)."""
        self.assertEqual(generate_daily_revenue(self.tenant, self.target_date), [])


class OrderDetailBitcoinPaymentCardTests(MadeFlowTestCase):
    """Order-detail toont "Bitcoin" als methode en "Betaald via Bitcoin"."""

    def setUp(self) -> None:
        super().setUp()
        from django.urls import reverse

        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            pickup_location=self.location,
            total=Decimal("12.50"),
            is_seen=True,
            fulfilment_type="pickup",
            payment_method="bitcoin",
        )
        self.url = reverse("orders:detail", kwargs={"order_id": self.order.pk})

    def test_detail_shows_bitcoin_method_and_paid_row(self) -> None:
        from payments.models import Payment

        Payment.objects.create(
            order=self.order,
            amount=Decimal("12.50"),
            status="paid",
            method="bitcoin",
            btcpay_invoice_id="inv_detail",
            paid_at=timezone.now(),
        )
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Bitcoin")  # get_payment_method_display
        self.assertContains(response, "Betaald via Bitcoin")
        self.assertNotContains(response, "Betaald via Mollie")

    def test_detail_without_paid_payment_shows_no_paid_row(self) -> None:
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Betaald via Bitcoin")
