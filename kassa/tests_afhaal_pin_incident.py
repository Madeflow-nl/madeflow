"""End-to-end regressietest van het KRS-2026-0748-incident (afhaal-pin settle-fix).

De hele keten in één test: een ``cod``-afhaalorder in ``ready_pickup`` -> pin-start ->
tweede pin-start (uit ongeduld) -> POS ``paid``-webhook -> order ``completed`` EN leest
overal als betaald (``is_paid`` True, pin-omzet in de dagomzet). Vóór de fix (A2/A3/A4)
viel de order terug naar ``processing`` en las als onbetaald; deze test borgt dat dat
niet meer kan.

``FrozenTimeMixin`` bevriest het geld-binnen-moment zodat de dagomzet-selectie
(``completed_at__date``) deterministisch is (geen klok-flakiness).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.pickup import start_pin_for_pickup
from orders.models import Order, OrderLine, PickupLocation
from orders.services.daily_revenue import generate_daily_revenue
from payments.models import MollieTerminal
from payments.services import PaymentService
from payments.services_terminal import POS_METHOD
from products.models import Product, ProductCategory

_POS_ID = "tr_incident_pin_1"
_WEBHOOK = "https://kassa.test/api/payments/webhook/"


def _pos_create_mock() -> MagicMock:
    m = MagicMock()
    m.id = _POS_ID
    return m


def _pos_paid_mock() -> MagicMock:
    m = MagicMock()
    m.status = "paid"
    m.id = _POS_ID
    m.method = POS_METHOD
    m.paid_at = "2026-05-06T12:00:00+00:00"
    return m


class AfhaalPinIncidentRegressionTests(FrozenTimeMixin, MadeFlowTestCase):
    """De incident-keten mag nooit meer terugvallen naar 'processing'/onbetaald."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop"
        )
        self.terminal = MollieTerminal.objects.create(
            tenant=self.tenant,
            location=self.location,
            mollie_terminal_id="term_1",
            label="Toonbank",
        )
        self.device = KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.user,
            device_token_hash="hash",
            selected_terminal=self.terminal,
        )
        self.category = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", ledger_category="8001"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Volkoren", is_active=True, vat_category=self.vat_laag
        )
        self.product.categories.add(self.category)

    def _order_with_line(self) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            payment_method="cod",
            fulfilment_type="pickup",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            pickup_location=self.location,
            total=Decimal("6.54"),
            total_tax=Decimal("0.54"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("3.00"),
            total_price=Decimal("6.00"),
            total_tax=Decimal("0.54"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def _start(self, mock_cls: MagicMock, order: Order, **kwargs: Any) -> None:
        client = MagicMock()
        client.payments.create.return_value = _pos_create_mock()
        client.payments.get.return_value = _pos_paid_mock()
        mock_cls.return_value = client
        start_pin_for_pickup(
            tenant=self.tenant,
            order_id=order.pk,
            device=self.device,
            webhook_url=_WEBHOOK,
            idempotency_key=kwargs.pop("idempotency_key", uuid4()),
            **kwargs,
        )

    @patch("payments.services.MollieClient")
    def test_incident_dubbele_start_rondt_af_leest_betaald_en_dagomzet(
        self, mock_cls: MagicMock
    ) -> None:
        order = self._order_with_line()

        # Eerste pin-start: marker True, pending POS-betaling.
        self._start(mock_cls, order)
        # Tweede pin-start uit ongeduld (NIEUWE sleutel): idempotent, marker overleeft.
        self._start(mock_cls, order, idempotency_key=uuid4())
        order.refresh_from_db()
        self.assertTrue(order.kassa_settle_on_payment)
        self.assertEqual(order.payments.filter(method=POS_METHOD).count(), 1)

        # De eerste betaling wordt paid via de webhook.
        PaymentService(tenant=self.tenant).process_webhook(_POS_ID)

        order.refresh_from_db()
        self.assertEqual(order.status, "completed")  # niet teruggevallen naar processing
        self.assertTrue(order.is_paid)  # leest overal als betaald (pointofsale)

        # Dagomzet: terminal-pin is Mollie-geld en landt onder 'mollie' (Payment.method-leidend).
        results = generate_daily_revenue(self.tenant, timezone.localdate())
        self.assertEqual(len(results), 1)
        methods = {b["method"] for b in results[0].payment_breakdown}
        self.assertIn("mollie", methods)
        self.assertNotIn("pin", methods)
        self.assertNotIn("cod", methods)

    @patch("payments.services.MollieClient")
    def test_baseline_enkele_start_rondt_af_en_leest_betaald(self, mock_cls: MagicMock) -> None:
        """Variant zonder tweede start: dezelfde keten blijft groen."""
        order = self._order_with_line()

        self._start(mock_cls, order)
        PaymentService(tenant=self.tenant).process_webhook(_POS_ID)

        order.refresh_from_db()
        self.assertEqual(order.status, "completed")
        self.assertTrue(order.is_paid)
