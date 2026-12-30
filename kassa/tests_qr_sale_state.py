"""Tests voor de statuspoll van een lopende kassa-betaling (``qr_sale_state``).

Kern: een verlopen BTCPay-invoice moet aan de kassa als 'failed' landen. De ORDER
blijft bij bitcoin bewust op ``pending`` (webshop-retry-pad), dus zonder deze tak
zou het kassascherm eeuwig "wachten op betaling" tonen. Het Mollie-pad (QR en
pinterminal) moet ongewijzigd blijven; dat borgen de regressietests hieronder.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from kassa.services.checkout import qr_sale_state
from orders.models import Order, PickupLocation
from payments.models import Payment


class QrSaleStateTests(MadeFlowTestCase):
    """De drie uitkomsten: paid, failed, waiting."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )

    def _order(self, *, payment_method: str, status: str = "pending") -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            payment_method=payment_method,
            fulfilment_type="counter",
            order_date=timezone.now(),
            total=Decimal("6.54"),
            pickup_date=date(2026, 8, 1),
            pickup_location=self.location,
        )

    def _payment(self, order: Order, *, method: str, status: str) -> Payment:
        return Payment.objects.create(
            order=order, amount=order.total or Decimal("0.00"), method=method, status=status
        )

    def test_afgeronde_order_is_paid(self) -> None:
        order = self._order(payment_method="bitcoin", status="completed")
        self.assertEqual(qr_sale_state(order), "paid")

    def test_lopende_bitcoin_betaling_is_waiting(self) -> None:
        order = self._order(payment_method="bitcoin")
        self._payment(order, method="bitcoin", status="pending")
        self.assertEqual(qr_sale_state(order), "waiting")

    def test_verlopen_bitcoin_invoice_is_failed(self) -> None:
        order = self._order(payment_method="bitcoin")
        self._payment(order, method="bitcoin", status="expired")
        # Zonder deze tak bleef het kassascherm hangen op "wachten op betaling".
        self.assertEqual(qr_sale_state(order), "failed")

    def test_ongeldige_bitcoin_invoice_is_failed(self) -> None:
        order = self._order(payment_method="bitcoin")
        self._payment(order, method="bitcoin", status="failed")
        self.assertEqual(qr_sale_state(order), "failed")

    def test_betaalde_bitcoin_order_nooit_failed(self) -> None:
        order = self._order(payment_method="bitcoin", status="completed")
        self._payment(order, method="bitcoin", status="expired")
        # Een eerdere verlopen poging mag een afgeronde verkoop niet omkeren.
        self.assertEqual(qr_sale_state(order), "paid")

    def _tafel_order(self) -> Order:
        """Een order zoals een lopende tafel hem echt heeft.

        Drie dingen die tegelijk waar zijn en die de eerste poging tot deze fix
        allemaal miste: de status is ``processing`` (open_table maakt hem zo, en
        van daaruit bestaat de overgang naar ``failed`` niet), de betaalmethode
        is ``not_paid`` tot het afrekenen, en ``at_open_table`` staat aan.
        """
        order = self._order(payment_method="not_paid", status="processing")
        order.at_open_table = True
        order.save(update_fields=["at_open_table"])
        return order

    def test_verlopen_bitcoin_invoice_op_een_tafel_is_failed(self) -> None:
        order = self._tafel_order()
        self._payment(order, method="bitcoin", status="expired")

        self.assertEqual(qr_sale_state(order), "failed")

    def test_verlopen_qr_op_een_tafel_is_failed(self) -> None:
        """Een Mollie-payment krijgt zijn ``method`` pas als hij betaald is.

        Een verlopen QR heeft dus een lege methode, en de order kan van
        ``processing`` nooit naar ``failed``. Zonder een eigen tafel-tak bleef
        het paneel eeuwig "wachten" tonen.
        """
        order = self._tafel_order()
        self._payment(order, method="", status="expired")

        self.assertEqual(qr_sale_state(order), "failed")

    def test_afgebroken_qr_op_een_tafel_is_failed(self) -> None:
        order = self._tafel_order()
        self._payment(order, method="", status="cancelled")

        self.assertEqual(qr_sale_state(order), "failed")

    def test_lopende_betaling_op_een_tafel_is_waiting(self) -> None:
        order = self._tafel_order()
        self._payment(order, method="", status="pending")

        self.assertEqual(qr_sale_state(order), "waiting")

    def test_tafel_zonder_betaling_is_waiting(self) -> None:
        self.assertEqual(qr_sale_state(self._tafel_order()), "waiting")

    def test_laatste_poging_telt_bij_meerdere_betalingen(self) -> None:
        order = self._order(payment_method="bitcoin")
        self._payment(order, method="bitcoin", status="expired")
        self._payment(order, method="bitcoin", status="pending")
        # Verlopen poging, daarna een verse: de kassa wacht weer.
        self.assertEqual(qr_sale_state(order), "waiting")


class QrSaleStateMollieUnchangedTests(MadeFlowTestCase):
    """Regressie: het Mollie-pad (QR en pinterminal) gedraagt zich als voorheen."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            fulfilment_type="counter",
            order_date=timezone.now(),
            total=Decimal("6.54"),
            pickup_date=date(2026, 8, 1),
            pickup_location=self.location,
        )

    def test_mollie_order_met_verlopen_payment_blijft_waiting(self) -> None:
        Payment.objects.create(
            order=self.order, amount=Decimal("6.54"), method="mollie", status="expired"
        )
        # Bij Mollie zet de webhook de order zelf op failed; de poll kijkt daar
        # naar. Deze tak mag het pin- en QR-pad niet vervroegd afbreken.
        self.assertEqual(qr_sale_state(self.order), "waiting")

    def test_mollie_order_op_failed_is_failed(self) -> None:
        self.order.status = "failed"
        self.order.save(update_fields=["status"])
        self.assertEqual(qr_sale_state(self.order), "failed")


class PosSaleStateTests(MadeFlowTestCase):
    """Pin op de terminal bij een AFHAAL-order (koude blik 22 augustus 2026).

    Zo'n order blijft bewust ``ready_pickup``, want de bestelling moet behouden
    blijven. De webhook kan die status niet naar ``failed`` transitioneren, dus zonder
    een eigen tak blijft het afhaalscherm "wachten" tonen terwijl er niets meer komt.
    """

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            payment_method="cod",
            fulfilment_type="pickup",
            order_date=timezone.now(),
            total=Decimal("6.54"),
            pickup_date=date(2026, 8, 1),
            pickup_location=self.location,
        )

    def _pos(self, status: str) -> Payment:
        from payments.services_terminal import POS_METHOD

        return Payment.objects.create(
            order=self.order, amount=Decimal("6.54"), method=POS_METHOD, status=status
        )

    def test_lopende_pin_is_waiting(self) -> None:
        self._pos("pending")
        self.assertEqual(qr_sale_state(self.order), "waiting")

    def test_verlopen_pin_op_afhaalorder_is_failed(self) -> None:
        self._pos("expired")
        self.assertEqual(qr_sale_state(self.order), "failed")

    def test_op_de_terminal_weggedrukte_pin_is_failed(self) -> None:
        self._pos("cancelled")
        self.assertEqual(qr_sale_state(self.order), "failed")

    def test_nieuwe_poging_na_een_dode_pin_is_weer_waiting(self) -> None:
        """Alleen de LAATSTE betaling telt: een oude dode pin mag een lopende tweede
        poging niet als mislukt tonen."""
        self._pos("expired")
        self._pos("pending")
        self.assertEqual(qr_sale_state(self.order), "waiting")

    def test_andere_betaalwijze_na_een_dode_pin_is_weer_waiting(self) -> None:
        """De kassier stapt over op QR nadat de pin stierf; die QR loopt gewoon."""
        self._pos("cancelled")
        Payment.objects.create(
            order=self.order, amount=Decimal("6.54"), method="mollie", status="pending"
        )
        self.assertEqual(qr_sale_state(self.order), "waiting")
