"""Tests voor de alert 'betaling ontvangen zonder actieve bestelling'.

Ontstaat als de betaal-webhook een order niet naar ``processing`` mag zetten
(bijvoorbeeld omdat hij al geannuleerd is). Voorheen bleef dat stil in de logs
staan terwijl er wel geld binnen was; prod-aanleiding KRS-2026-0478. Wegklikbaar:
de bakker beslist zelf of hij alsnog levert of terugbetaalt, er is geen service
die de melding automatisch sluit.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import override_settings
from django.utils import timezone

from alerts.models import Alert
from alerts.services import AlertService
from core.models import Tenant
from core.test_base import TwoTenantTestCase
from orders.models import Order
from payments.models import Payment

_ALERT_TYPE = "payment_without_order_activation"


class PaymentWithoutActivationAlertTests(TwoTenantTestCase):
    def _order(self, tenant: Tenant, *, status: str = "cancelled") -> Order:
        return Order.objects.create(
            tenant=tenant,
            customer=self.customer if tenant == self.tenant else self.other_customer,
            status=status,
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("12.00"),
        )

    def _open_alerts(self, tenant: Tenant) -> int:
        return Alert.objects.filter(tenant=tenant, alert_type=_ALERT_TYPE, is_read=False).count()

    def test_creates_alert_with_amount_and_order_number(self) -> None:
        order = self._order(self.tenant)

        AlertService.create_payment_without_activation_alert(order, amount=Decimal("12.00"))

        alert = Alert.objects.get(tenant=self.tenant, alert_type=_ALERT_TYPE)
        self.assertIn(order.order_number, alert.title)
        self.assertIn("12,00", alert.message)
        self.assertEqual(alert.related_object_id, order.pk)

    def test_repeated_webhook_does_not_stack_alerts(self) -> None:
        order = self._order(self.tenant)

        AlertService.create_payment_without_activation_alert(order, amount=Decimal("12.00"))
        AlertService.create_payment_without_activation_alert(order, amount=Decimal("12.00"))

        self.assertEqual(self._open_alerts(self.tenant), 1)

    def test_second_order_gets_its_own_alert(self) -> None:
        eerste = self._order(self.tenant)
        tweede = self._order(self.tenant)

        AlertService.create_payment_without_activation_alert(eerste, amount=Decimal("12.00"))
        AlertService.create_payment_without_activation_alert(tweede, amount=Decimal("5.00"))

        self.assertEqual(self._open_alerts(self.tenant), 2)

    def test_alert_is_dismissible(self) -> None:
        """De bakker handelt dit met de hand af; geen service sluit de melding."""
        self.assertTrue(AlertService.is_dismissible(_ALERT_TYPE))

    def test_alert_lands_on_the_own_tenant(self) -> None:
        order = self._order(self.other_tenant)

        AlertService.create_payment_without_activation_alert(order, amount=Decimal("12.00"))

        self.assertEqual(self._open_alerts(self.tenant), 0)
        self.assertEqual(self._open_alerts(self.other_tenant), 1)


@override_settings(MOLLIE_API_KEY="test_mock_key")
class WebhookSkipsLiveOrderTests(TwoTenantTestCase):
    """Een betaling op een order die al leeft is geen 'geld zonder bestelling'.

    Een kassatafel staat vanaf het openen op ``processing`` (``not_paid``); de
    pin-webhook daarna mag geen alert geven (prod: KRS-2026-2196, 2203).
    """

    def _paid_webhook(
        self, mock_client_class: MagicMock, order: Order, *, method: str = "pointofsale"
    ) -> None:
        mollie_id = f"tr_levend_{order.pk}"
        Payment.objects.create(
            order=order, mollie_payment_id=mollie_id, amount=order.total, status="pending"
        )
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        mollie_payment = MagicMock()
        mollie_payment.id = mollie_id
        mollie_payment.status = "paid"
        mollie_payment.method = method
        mollie_payment.paid_at = "2026-10-17T06:42:33+00:00"
        mock_client_class.return_value.payments.get.return_value = mollie_payment

        from payments.services import PaymentService

        PaymentService(tenant=self.tenant).process_webhook(mollie_id)

    def _alerts(self, order: Order) -> int:
        return Alert.objects.filter(
            tenant=self.tenant, alert_type=_ALERT_TYPE, related_object_id=order.pk
        ).count()

    @patch("payments.services.MollieClient")
    def test_table_paid_by_pin_gives_no_alert(self, mock_client_class: MagicMock) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            fulfilment_type="counter",
            payment_method="not_paid",
            order_date=timezone.now(),
            total=Decimal("21.25"),
        )

        self._paid_webhook(mock_client_class, order)

        self.assertEqual(self._alerts(order), 0)
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")

    @patch("payments.services.MollieClient")
    def test_payment_on_ready_order_gives_no_alert(self, mock_client_class: MagicMock) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_shipping",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("12.00"),
        )

        self._paid_webhook(mock_client_class, order, method="ideal")

        self.assertEqual(self._alerts(order), 0)
        order.refresh_from_db()
        self.assertEqual(order.status, "ready_shipping")


class WebhookRaisesTheAlertTests(TwoTenantTestCase):
    """De alert komt echt uit het webhook-pad, niet alleen uit de service-aanroep."""

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.services.MollieClient")
    def test_payment_on_cancelled_order_alerts(self, mock_client_class: MagicMock) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="cancelled",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("12.00"),
        )
        Payment.objects.create(
            order=order,
            mollie_payment_id="tr_op_geannuleerd",
            amount=Decimal("12.00"),
            status="pending",
        )
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        mock_client = MagicMock()
        mock_client_class.return_value = mock_client
        mollie_payment = MagicMock()
        mollie_payment.id = "tr_op_geannuleerd"
        mollie_payment.status = "paid"
        mollie_payment.method = "ideal"
        mollie_payment.paid_at = "2026-07-26T12:00:00+00:00"
        mock_client.payments.get.return_value = mollie_payment

        from payments.services import PaymentService

        PaymentService(tenant=self.tenant).process_webhook("tr_op_geannuleerd")

        alert = Alert.objects.filter(
            tenant=self.tenant, alert_type=_ALERT_TYPE, related_object_id=order.pk
        ).first()
        self.assertIsNotNone(alert)
        assert alert is not None
        self.assertIn("12,00", alert.message)
        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
