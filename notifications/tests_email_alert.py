"""Tests for email failure alerts via the Alert system."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from anymail.exceptions import AnymailRequestsAPIError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from alerts.models import Alert
from core.constants import ALERT_TYPE_EMAIL_FAILED
from core.models import Tenant
from customers.models import Customer
from notifications.services import send_email
from orders.models import Order, PickupLocation


def _make_anymail_error(status_code: int) -> AnymailRequestsAPIError:
    """Create an AnymailRequestsAPIError with a given status_code."""
    response = MagicMock()
    response.status_code = status_code
    return AnymailRequestsAPIError(response=response)


_TEMPLATE = "emails/order_confirmed_pickup.html"
_CONTEXT = {"subject": "Test Subject"}
_RECIPIENT = "test@example.com"


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    DEFAULT_FROM_EMAIL="noreply@example.com",
)
@patch("notifications.services.render_to_string", return_value="<p>test</p>")
class EmailFailureAlertTests(TestCase):
    """Tests for Alert creation on email send failure."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(slug="default")
        self.customer = Customer.objects.create(
            name="Test Klant",
            email=_RECIPIENT,
            tenant=self.tenant,
        )
        self.location = PickupLocation.objects.create(
            name="Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )
        self.order = Order.objects.create(
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-15",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("7.50"),
            fulfilment_type="pickup",
            tenant=self.tenant,
        )

    @patch("notifications.services.time.sleep")
    @patch("notifications.services.EmailMultiAlternatives.send")
    def test_alert_created_on_failure(
        self,
        mock_send: MagicMock,
        mock_sleep: MagicMock,
        _mock_render: MagicMock,
    ) -> None:
        """An Alert with type email_failed is created on definitive failure."""
        mock_send.side_effect = _make_anymail_error(400)

        result = send_email(_TEMPLATE, _CONTEXT, _RECIPIENT, tenant=self.tenant, order=self.order)

        self.assertFalse(result)
        alert = Alert.objects.get(tenant=self.tenant, alert_type=ALERT_TYPE_EMAIL_FAILED)
        self.assertEqual(alert.title, "Email niet verzonden")
        self.assertIn(_TEMPLATE, alert.message)
        self.assertIn(_RECIPIENT, alert.message)
        self.assertIn("HTTP 400", alert.message)
        self.assertEqual(
            alert.link,
            reverse("orders:detail", kwargs={"order_id": self.order.pk}),
        )
        self.assertEqual(alert.related_object_type, "order")
        self.assertEqual(alert.related_object_id, self.order.pk)

    @patch("notifications.services.time.sleep")
    @patch("notifications.services.EmailMultiAlternatives.send")
    def test_alert_on_generic_exception(
        self,
        mock_send: MagicMock,
        mock_sleep: MagicMock,
        _mock_render: MagicMock,
    ) -> None:
        """An Alert is created for non-Anymail exceptions too."""
        mock_send.side_effect = ConnectionError("connection refused")

        result = send_email(_TEMPLATE, _CONTEXT, _RECIPIENT, tenant=self.tenant, order=self.order)

        self.assertFalse(result)
        alert = Alert.objects.get(tenant=self.tenant, alert_type=ALERT_TYPE_EMAIL_FAILED)
        self.assertIn("connection refused", alert.message)

    @patch("notifications.email_queue.alerts.send_provider_alert")
    @patch("notifications.services.time.sleep")
    @patch("notifications.services.EmailMultiAlternatives.send")
    def test_provider_alert_on_auth_failure(
        self,
        mock_send: MagicMock,
        mock_sleep: MagicMock,
        mock_provider_alert: MagicMock,
        _mock_render: MagicMock,
    ) -> None:
        """Een 401 (provider-auth) alarmeert ook platform-admin, niet enkel de tenant.

        Het directe verzendpad (cron) miste dit; een afgekeurde/verwisselde token
        bleef daardoor onzichtbaar voor de beheerder (incident 29 jun 2026).
        """
        mock_send.side_effect = _make_anymail_error(401)

        result = send_email(
            _TEMPLATE,
            _CONTEXT,
            _RECIPIENT,
            tenant=self.tenant,
            order=self.order,
            email_type="order_reminder",
        )

        self.assertFalse(result)
        mock_provider_alert.assert_called_once()
        kwargs = mock_provider_alert.call_args.kwargs
        self.assertEqual(kwargs["status_code"], 401)
        self.assertEqual(kwargs["tenant_id"], self.tenant.pk)
        # De per-tenant alert blijft daarnaast gewoon bestaan.
        self.assertTrue(
            Alert.objects.filter(tenant=self.tenant, alert_type=ALERT_TYPE_EMAIL_FAILED).exists()
        )

    @patch("notifications.email_queue.alerts.send_provider_alert")
    @patch("notifications.services.time.sleep")
    @patch("notifications.services.EmailMultiAlternatives.send")
    def test_no_provider_alert_on_tenant_data_error(
        self,
        mock_send: MagicMock,
        mock_sleep: MagicMock,
        mock_provider_alert: MagicMock,
        _mock_render: MagicMock,
    ) -> None:
        """Een 400 (slecht adres/content) is tenant-data, geen provider-alarm."""
        mock_send.side_effect = _make_anymail_error(400)

        send_email(_TEMPLATE, _CONTEXT, _RECIPIENT, tenant=self.tenant, order=self.order)

        mock_provider_alert.assert_not_called()

    @patch("notifications.services.time.sleep")
    @patch("notifications.services.EmailMultiAlternatives.send")
    def test_no_alert_when_tenant_is_none(
        self,
        mock_send: MagicMock,
        mock_sleep: MagicMock,
        _mock_render: MagicMock,
    ) -> None:
        """No Alert is created when tenant is None (no crash)."""
        mock_send.side_effect = _make_anymail_error(400)

        result = send_email(_TEMPLATE, _CONTEXT, _RECIPIENT, tenant=None)

        self.assertFalse(result)
        self.assertEqual(Alert.objects.filter(alert_type=ALERT_TYPE_EMAIL_FAILED).count(), 0)

    @patch("notifications.services.time.sleep")
    @patch("notifications.services.EmailMultiAlternatives.send")
    def test_alert_service_failure_does_not_break_send_email(
        self,
        mock_send: MagicMock,
        mock_sleep: MagicMock,
        _mock_render: MagicMock,
    ) -> None:
        """If AlertService.create() itself fails, send_email still returns False."""
        mock_send.side_effect = _make_anymail_error(400)

        with patch(
            "notifications.services.AlertService.create", side_effect=RuntimeError("db down")
        ):
            result = send_email(
                _TEMPLATE, _CONTEXT, _RECIPIENT, tenant=self.tenant, order=self.order
            )

        self.assertFalse(result)
        # No alert created because AlertService.create() failed
        self.assertEqual(Alert.objects.filter(alert_type=ALERT_TYPE_EMAIL_FAILED).count(), 0)

    @patch("notifications.services.time.sleep")
    @patch("notifications.services.EmailMultiAlternatives.send")
    def test_alert_without_order_has_no_link(
        self,
        mock_send: MagicMock,
        mock_sleep: MagicMock,
        _mock_render: MagicMock,
    ) -> None:
        """Alert created without order has empty link and no related_object."""
        mock_send.side_effect = _make_anymail_error(403)

        result = send_email(_TEMPLATE, _CONTEXT, _RECIPIENT, tenant=self.tenant, order=None)

        self.assertFalse(result)
        alert = Alert.objects.get(tenant=self.tenant, alert_type=ALERT_TYPE_EMAIL_FAILED)
        self.assertEqual(alert.link, "")
        self.assertEqual(alert.related_object_type, "")
        self.assertIsNone(alert.related_object_id)
