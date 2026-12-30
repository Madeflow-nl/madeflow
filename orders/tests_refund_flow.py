"""Tests voor refund-flow uit COMMIT_2.

In een aparte file gehouden zodat ``orders/tests_order_cancel.py`` niet
voorbij zijn baseline groeit (zie Tripwire-vooruitkijk in
``docs/plans/PLAN_MOLLIE_REFUND_BORGING.md``). Hier:
- ``OrderCancelService.refund_only`` idempotency en error-pad
- ``cancel()`` met refund=True waar Mollie raise -> ``refund_error`` flow
- ``retry_refund`` view: happy/fail/idempotent/no-payment/tenant-isolation
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from mollie.api.error import Error as MollieError

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order, PickupLocation
from orders.services.order_cancel import OrderCancelService
from payments.models import Payment


class RefundOnlyServiceTests(TestCase):
    """Tests voor ``OrderCancelService.refund_only`` (publieke methode uit COMMIT_2)."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        # Zorg dat de tenant geen demo is en notification_email gevuld is,
        # anders skipt de fail-mail in send_refund_failed_to_owner.
        self.tenant.is_demo = False
        self.tenant.notification_email = "bakker@example.nl"
        self.tenant.notification_preference = "email"
        self.tenant.save(update_fields=["is_demo", "notification_email", "notification_preference"])
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Refund", email="r@test.nl"
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel R", type="shop", is_active=True
        )
        self.service = OrderCancelService()

    def _order_with_paid_mollie(self, amount: Decimal = Decimal("25.00")) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="cancelled",
            payment_method="mollie",
            order_date=timezone.now(),
            total=amount,
            pickup_date=date(2026, 3, 15),
            pickup_location=self.location,
        )
        Payment.objects.create(
            order=order,
            amount=amount,
            status="paid",
            mollie_payment_id="tr_refund_only_test",
            paid_at=timezone.now(),
        )
        return order

    def _order_without_mollie(self) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="cancelled",
            payment_method="cod",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            pickup_date=date(2026, 3, 15),
            pickup_location=self.location,
        )

    def test_refund_only_no_paid_payment_returns_false_none(self) -> None:
        """No-op zonder Mollie-payment: (False, None), geen Mollie-call."""
        order = self._order_without_mollie()
        with patch("payments.services.PaymentService") as mock_svc_class:
            success, error = self.service.refund_only(order)
        self.assertFalse(success)
        self.assertIsNone(error)
        mock_svc_class.return_value.create_refund.assert_not_called()

    def test_refund_only_already_refunded_returns_false_none(self) -> None:
        """Idempotent: tweede aanroep op order met refunded_at gezet doet niets."""
        order = self._order_with_paid_mollie()
        order.refunded_at = timezone.now()
        order.save(update_fields=["refunded_at"])

        with patch("payments.services.PaymentService") as mock_svc_class:
            success, error = self.service.refund_only(order, reason="Probeer 2x")

        self.assertFalse(success)
        self.assertIsNone(error)
        mock_svc_class.return_value.create_refund.assert_not_called()

    @patch("payments.services.PaymentService")
    def test_refund_only_happy_path_does_not_set_refunded_at_directly(
        self, mock_svc_class: Any
    ) -> None:
        """Optie B (COMMIT_3): refunded_at wordt pas door de webhook-sync gezet."""
        order = self._order_with_paid_mollie()
        success, error = self.service.refund_only(order, reason="Klant retour")
        self.assertTrue(success)
        self.assertIsNone(error)
        order.refresh_from_db()
        # Niet meer hier gezet; volgt pas op Mollie's terminal status-overgang.
        self.assertIsNone(order.refunded_at)

    @patch("payments.services.PaymentService")
    def test_refund_only_mollie_error_stores_last_refund_error_and_mails(
        self, mock_svc_class: Any
    ) -> None:
        """Bij Mollie-fout: error in payment.metadata, mailoutbox bevat baker-mail."""
        order = self._order_with_paid_mollie()
        mock_svc_class.return_value.create_refund.side_effect = MollieError("Insufficient balance")

        success, error = self.service.refund_only(order, reason="Klant retour")

        self.assertFalse(success)
        self.assertIsNotNone(error)
        assert error is not None  # mypy
        self.assertIn("Insufficient balance", error)

        payment = order.payments.first()
        assert payment is not None
        self.assertIn("last_refund_error", payment.metadata)
        self.assertIn("Insufficient balance", payment.metadata["last_refund_error"]["message"])
        self.assertIn("at", payment.metadata["last_refund_error"])

        # Mailoutbox bevat de bakker-mail voor de mislukte refund.
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("bakker@example.nl", mail.outbox[0].to)

        # Geen refunded_at omdat de Mollie-call faalde.
        order.refresh_from_db()
        self.assertIsNone(order.refunded_at)


class CancelWithRefundFailureTests(TestCase):
    """Tests voor cancel() return-dict bij refund-fail (COMMIT_2 uitbreiding)."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.tenant.is_demo = False
        self.tenant.notification_email = "bakker@example.nl"
        self.tenant.notification_preference = "email"
        self.tenant.save(update_fields=["is_demo", "notification_email", "notification_preference"])
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Cancel-Fail", email="cf@test.nl"
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel CF", type="shop", is_active=True
        )

    @patch("payments.services.PaymentService")
    def test_cancel_with_refund_mollie_error_keeps_order_cancelled(
        self, mock_svc_class: Any
    ) -> None:
        """Refund-fail laat de cancel intact en vult refund_error."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            pickup_date=date(2026, 3, 15),
            pickup_location=self.location,
        )
        Payment.objects.create(
            order=order,
            amount=Decimal("12.50"),
            status="paid",
            mollie_payment_id="tr_cancel_fail",
            paid_at=timezone.now(),
        )
        mock_svc_class.return_value.create_refund.side_effect = MollieError("Gateway timeout")

        svc = OrderCancelService()
        result = svc.cancel(order, refund=True, reason="Klant terug")

        self.assertTrue(result["cancelled"])
        self.assertFalse(result["refunded"])
        refund_error = result["refund_error"]
        self.assertIsNotNone(refund_error)
        assert isinstance(refund_error, str)
        self.assertIn("Gateway timeout", refund_error)
        self.assertTrue(result["bakker_mail_sent"])

        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
        self.assertIsNone(order.refunded_at)


class RetryRefundViewTests(TestCase):
    """Tests voor de ``orders:retry_refund`` view."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.tenant.is_demo = False
        self.tenant.notification_email = "bakker@example.nl"
        self.tenant.notification_preference = "email"
        self.tenant.save(update_fields=["is_demo", "notification_email", "notification_preference"])
        self.client = Client()
        self.user = User.objects.create_user(
            username="staffuser_retry", password="testpass123", is_staff=True
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="staffuser_retry", password="testpass123")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Retry", email="retry@test.nl"
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel Re", type="shop", is_active=True
        )

    def _order_with_paid_mollie(self) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="cancelled",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("18.50"),
            pickup_date=date(2026, 3, 15),
            pickup_location=self.location,
        )
        Payment.objects.create(
            order=order,
            amount=Decimal("18.50"),
            status="paid",
            mollie_payment_id="tr_retry_view",
            paid_at=timezone.now(),
        )
        return order

    @patch("payments.services.PaymentService")
    def test_retry_refund_success_redirects_with_success_message(self, mock_svc_class: Any) -> None:
        """Retry happy path: Mollie-call gedaan, refunded_at nog niet (webhook volgt)."""
        order = self._order_with_paid_mollie()
        url = reverse("orders:retry_refund", kwargs={"order_id": order.id})

        response = self.client.post(url)

        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        # Optie B: refunded_at pas bij webhook-confirmed.
        self.assertIsNone(order.refunded_at)
        mock_svc_class.return_value.create_refund.assert_called_once()

    @patch("payments.services.PaymentService")
    def test_retry_refund_mollie_error_redirects_with_error_message(
        self, mock_svc_class: Any
    ) -> None:
        order = self._order_with_paid_mollie()
        mock_svc_class.return_value.create_refund.side_effect = MollieError("Account suspended")
        url = reverse("orders:retry_refund", kwargs={"order_id": order.id})

        response = self.client.post(url)

        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertIsNone(order.refunded_at)

    def test_retry_refund_on_already_refunded_redirects_with_info(self) -> None:
        order = self._order_with_paid_mollie()
        order.refunded_at = timezone.now()
        order.save(update_fields=["refunded_at"])

        url = reverse("orders:retry_refund", kwargs={"order_id": order.id})
        with patch("payments.services.PaymentService") as mock_svc_class:
            response = self.client.post(url)

        self.assertEqual(response.status_code, 302)
        mock_svc_class.return_value.create_refund.assert_not_called()

    def test_retry_refund_get_returns_405(self) -> None:
        order = self._order_with_paid_mollie()
        url = reverse("orders:retry_refund", kwargs={"order_id": order.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 405)

    def test_retry_refund_other_tenant_returns_404(self) -> None:
        from products.models import PriceCategory

        other_tenant = Tenant.objects.create(
            name="Andere bakkerij retry", domain="andere-retry.nl", slug="andere-retry"
        )
        PriceCategory.objects.create(
            tenant=other_tenant, name="Retail", slug="retail", is_default=True
        )
        other_customer = Customer.objects.create(
            tenant=other_tenant, name="Andere R", email="ar@test.nl"
        )
        other_location = PickupLocation.objects.create(
            tenant=other_tenant, name="Andere W R", type="shop", is_active=True
        )
        other_order = Order.objects.create(
            tenant=other_tenant,
            customer=other_customer,
            status="cancelled",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            pickup_date=date(2026, 3, 15),
            pickup_location=other_location,
        )

        url = reverse("orders:retry_refund", kwargs={"order_id": other_order.id})
        response = self.client.post(url)
        self.assertEqual(response.status_code, 404)

    @override_settings()
    def test_retry_refund_without_login_redirects_to_login(self) -> None:
        order = self._order_with_paid_mollie()
        self.client.logout()
        url = reverse("orders:retry_refund", kwargs={"order_id": order.id})
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers.get("Location", ""))


class RefundSyncViewTests(TestCase):
    """Tests voor ``orders:refund_sync`` view (COMMIT_3 Status verversen-knop)."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.tenant.is_demo = False
        self.tenant.notification_email = "bakker@example.nl"
        self.tenant.notification_preference = "email"
        # COMMIT_4: refund vereist eigen tenant.mollie_api_key.
        self.tenant.mollie_api_key = "test_tenant_refund_key"
        self.tenant.save(
            update_fields=[
                "is_demo",
                "notification_email",
                "notification_preference",
                "mollie_api_key",
            ]
        )
        self.client = Client()
        self.user = User.objects.create_user(
            username="staffuser_sync", password="testpass123", is_staff=True
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="staffuser_sync", password="testpass123")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Sync", email="sync@test.nl"
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel Sync", type="shop", is_active=True
        )

    def _order_with_pending_refund(self) -> Order:
        from payments.models import Refund

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="cancelled",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("18.50"),
            pickup_date=date(2026, 3, 15),
            pickup_location=self.location,
        )
        payment = Payment.objects.create(
            order=order,
            amount=Decimal("18.50"),
            status="paid",
            mollie_payment_id="tr_sync_test",
            paid_at=timezone.now(),
        )
        Refund.objects.create(
            payment=payment,
            mollie_refund_id="re_sync_pending",
            amount=Decimal("18.50"),
            status=Refund.STATUS_PENDING,
        )
        return order

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.refund_service.MollieClient")
    def test_refund_sync_promotes_pending_to_refunded(self, mock_client_class: Any) -> None:
        from payments.models import Refund

        order = self._order_with_pending_refund()
        mock_client = mock_client_class.return_value
        mock_mollie_payment = mock_client.payments.get.return_value
        mock_mollie_refund = type("M", (), {"id": "re_sync_pending", "status": "refunded"})()
        mock_mollie_payment.refunds.list.return_value = [mock_mollie_refund]

        url = reverse("orders:refund_sync", kwargs={"order_id": order.id})
        response = self.client.post(url)

        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertIsNotNone(order.refunded_at)
        refund = Refund.objects.get(mollie_refund_id="re_sync_pending")
        self.assertEqual(refund.status, Refund.STATUS_REFUNDED)

    def test_refund_sync_without_paid_payment_returns_info(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="cancelled",
            payment_method="cod",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            pickup_date=date(2026, 3, 15),
            pickup_location=self.location,
        )
        url = reverse("orders:refund_sync", kwargs={"order_id": order.id})
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)

    def test_refund_sync_get_returns_405(self) -> None:
        order = self._order_with_pending_refund()
        url = reverse("orders:refund_sync", kwargs={"order_id": order.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 405)

    def test_refund_sync_other_tenant_returns_404(self) -> None:
        from products.models import PriceCategory

        other_tenant = Tenant.objects.create(
            name="Andere sync", domain="andere-sync.nl", slug="andere-sync"
        )
        PriceCategory.objects.create(
            tenant=other_tenant, name="Retail", slug="retail", is_default=True
        )
        other_customer = Customer.objects.create(
            tenant=other_tenant, name="Andere S", email="as@test.nl"
        )
        other_location = PickupLocation.objects.create(
            tenant=other_tenant, name="Andere W S", type="shop", is_active=True
        )
        other_order = Order.objects.create(
            tenant=other_tenant,
            customer=other_customer,
            status="cancelled",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            pickup_date=date(2026, 3, 15),
            pickup_location=other_location,
        )

        url = reverse("orders:refund_sync", kwargs={"order_id": other_order.id})
        response = self.client.post(url)
        self.assertEqual(response.status_code, 404)


class TenantKeyMissingTests(TestCase):
    """COMMIT_4: tenant zonder eigen ``mollie_api_key`` kan geen refund doen.

    Echte integratie-test door PaymentService te laten doorlopen naar
    RefundService. Geen mocks op PaymentService zodat we de volledige keten
    valideren tot aan ``RefundKeyMissingError`` en de fail-mail flow.
    """

    def setUp(self) -> None:
        from payments.models import Payment

        self.tenant = Tenant.objects.get(pk=1)
        self.tenant.is_demo = False
        self.tenant.notification_email = "bakker@example.nl"
        self.tenant.notification_preference = "email"
        self.tenant.mollie_api_key = ""  # Bewust LEEG: dat is de scenario.
        self.tenant.save(
            update_fields=[
                "is_demo",
                "notification_email",
                "notification_preference",
                "mollie_api_key",
            ]
        )
        self.client = Client()
        self.user = User.objects.create_user(
            username="staffuser_nokey", password="testpass123", is_staff=True
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="staffuser_nokey", password="testpass123")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="NoKey", email="nokey@test.nl"
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel NoKey", type="shop", is_active=True
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("18.50"),
            pickup_date=date(2026, 3, 15),
            pickup_location=self.location,
        )
        self.payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("18.50"),
            status="paid",
            mollie_payment_id="tr_nokey_test",
            paid_at=timezone.now(),
        )

    @override_settings(MOLLIE_API_KEY="test_settings_fallback")
    def test_cancel_with_refund_on_tenant_without_key_records_error_and_mails(
        self,
    ) -> None:
        """Order is cancelled, refund_error gevuld, bakker-mail verstuurd, geen Refund-record."""
        from payments.models import Refund

        svc = OrderCancelService()
        result = svc.cancel(self.order, refund=True, reason="Klant retour")

        self.assertTrue(result["cancelled"])
        self.assertFalse(result["refunded"])
        refund_error = result["refund_error"]
        self.assertIsNotNone(refund_error)
        assert isinstance(refund_error, str)
        self.assertIn("geen eigen Mollie-key", refund_error)
        self.assertTrue(result["bakker_mail_sent"])

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "cancelled")
        self.assertIsNone(self.order.refunded_at)
        self.assertEqual(Refund.objects.filter(payment=self.payment).count(), 0)

        # Cancel-flow stuurt twee mails: klant-annulerings-mail en bakker-fail-mail.
        bakker_mails = [m for m in mail.outbox if "bakker@example.nl" in m.to]
        self.assertEqual(len(bakker_mails), 1)
        body_html = (
            str(bakker_mails[0].alternatives[0][0])
            if isinstance(bakker_mails[0], EmailMultiAlternatives) and bakker_mails[0].alternatives
            else bakker_mails[0].body
        )
        self.assertIn("geen eigen Mollie-key", body_html)

    @override_settings(MOLLIE_API_KEY="test_settings_fallback")
    def test_retry_refund_view_on_tenant_without_key_shows_error_message(self) -> None:
        """Retry-view op tenant zonder eigen key: 302 + messages.error."""
        self.order.status = "cancelled"
        self.order.save(update_fields=["status"])
        url = reverse("orders:retry_refund", kwargs={"order_id": self.order.id})

        response = self.client.post(url)

        self.assertEqual(response.status_code, 302)
        self.order.refresh_from_db()
        self.assertIsNone(self.order.refunded_at)


class RefundOnlyOnCancelledOrderTests(TestCase):
    """Terugbetalen hoort bij een bestelling die van tafel is, niet bij een geleverde.

    Sinds v2.85.2 staat de refund-partial in de actieve betaalkaart, die op elke
    orderdetail rendert. De partial had geen statusgrens, dus op een gewone
    betaalde bestelling verscheen een knop die in een klik het hele bedrag
    terugstortte. `docs/features/mollie-refund.md` beloofde die grens al
    ("beschikbaar na annulering"); deze tests leggen hem vast.
    """

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.tenant.is_demo = False
        self.tenant.save(update_fields=["is_demo"])
        self.client = Client()
        self.user = User.objects.create_user(
            username="staffuser_gate", password="testpass123", is_staff=True
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="staffuser_gate", password="testpass123")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Gate", email="gate@test.nl"
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel Gate", type="shop", is_active=True
        )

    def _paid_order(self, status: str) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("45.00"),
            pickup_date=date(2026, 3, 15),
            pickup_location=self.location,
        )
        Payment.objects.create(
            order=order,
            amount=Decimal("45.00"),
            status="paid",
            # Uniek per order: mollie_payment_id heeft een unique constraint en
            # een test maakt er soms twee.
            mollie_payment_id=f"tr_gate_{order.pk}",
            paid_at=timezone.now(),
        )
        return order

    @patch("payments.services.PaymentService")
    def test_post_op_geleverde_bestelling_stort_niets_terug(self, mock_svc_class: Any) -> None:
        """De kern: een POST op een opgehaalde bestelling raakt Mollie niet."""
        order = self._paid_order("completed")
        url = reverse("orders:retry_refund", kwargs={"order_id": order.id})

        response = self.client.post(url)

        self.assertEqual(response.status_code, 302)
        mock_svc_class.return_value.create_refund.assert_not_called()
        order.refresh_from_db()
        self.assertIsNone(order.refunded_at)

    @patch("payments.services.PaymentService")
    def test_post_op_lopende_bestelling_stort_niets_terug(self, mock_svc_class: Any) -> None:
        order = self._paid_order("processing")
        url = reverse("orders:retry_refund", kwargs={"order_id": order.id})

        self.client.post(url)

        mock_svc_class.return_value.create_refund.assert_not_called()

    @patch("payments.services.PaymentService")
    def test_geannuleerde_bestelling_mag_wel(self, mock_svc_class: Any) -> None:
        """De grens mag het bedoelde pad niet dichtzetten."""
        order = self._paid_order("cancelled")
        url = reverse("orders:retry_refund", kwargs={"order_id": order.id})

        self.client.post(url)

        mock_svc_class.return_value.create_refund.assert_called_once()

    def test_knop_staat_niet_op_een_geleverde_bestelling(self) -> None:
        order = self._paid_order("completed")

        response = self.client.get(reverse("orders:detail", kwargs={"order_id": order.id}))

        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertNotIn("Alsnog terugbetalen", body)
        # Ook de kop weg: een kale sectie "Terugbetaling" zonder inhoud zou de
        # bakker laten denken dat er iets te doen valt.
        self.assertNotIn("Terugbetaling", body)

    def test_knop_staat_wel_op_een_geannuleerde_bestelling(self) -> None:
        order = self._paid_order("cancelled")

        response = self.client.get(reverse("orders:detail", kwargs={"order_id": order.id}))

        self.assertIn("Alsnog terugbetalen", response.content.decode())

    def test_summary_vlaggen_volgen_de_status(self) -> None:
        from payments.refund_totals import refund_summary

        geleverd = refund_summary(self._paid_order("completed"))
        geannuleerd = refund_summary(self._paid_order("cancelled"))

        self.assertFalse(geleverd["may_start_refund"])
        self.assertFalse(geleverd["show_refund_block"])
        self.assertTrue(geannuleerd["may_start_refund"])
        self.assertTrue(geannuleerd["show_refund_block"])
