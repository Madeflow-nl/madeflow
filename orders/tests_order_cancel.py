"""Tests for OrderCancelService and cancellation reason flow."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order, OrderStatusLog, PickupLocation
from orders.services.order_cancel import OrderCancelService
from orders.services.order_status import InvalidTransitionError
from payments.models import Payment


class OrderCancelServiceTests(TestCase):
    """Tests for the cancel flow."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Test", email="test@test.nl"
        )
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        self.service = OrderCancelService()

    def _create_order(self, status: str = "processing", payment_method: str = "cod") -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            payment_method=payment_method,
            order_date=timezone.now(),
            total=Decimal("25.00"),
            pickup_date=date(2026, 3, 15),
            pickup_location=self.location,
        )

    def test_cancel_processing_order(self) -> None:
        """Processing order can be cancelled."""
        order = self._create_order(status="processing")
        result = self.service.cancel(order, reason="Klant belde af")
        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
        self.assertTrue(result["cancelled"])

    def test_cancel_stores_reason(self) -> None:
        """Cancellation reason is stored on the order."""
        order = self._create_order(status="processing")
        self.service.cancel(order, reason="Fout in bestelling")
        order.refresh_from_db()
        self.assertEqual(order.cancellation_reason, "Fout in bestelling")

    def test_cancel_creates_audit_log(self) -> None:
        """Cancellation creates an audit log entry."""
        order = self._create_order(status="processing")
        self.service.cancel(order, reason="Test")
        log = OrderStatusLog.objects.filter(order=order).first()
        self.assertIsNotNone(log)
        assert log is not None  # mypy narrowing
        self.assertEqual(log.new_status, "cancelled")
        self.assertEqual(log.reason, "Test")

    def test_cancel_completed_order_raises(self) -> None:
        """Completed orders cannot be cancelled."""
        order = self._create_order(status="completed")
        # completed -> cancelled is not in ALLOWED_TRANSITIONS
        with self.assertRaises(InvalidTransitionError):
            self.service.cancel(order)

    def test_cancel_without_refund(self) -> None:
        """Cancel without refund flag does not attempt refund."""
        order = self._create_order(status="processing")
        result = self.service.cancel(order, refund=False)
        self.assertTrue(result["cancelled"])
        self.assertFalse(result["refunded"])

    def test_cancel_default_sends_email_and_sets_email_sent(self) -> None:
        """Default cancel enqueuet de cancelled-mail en zet email_sent=True (regressie)."""
        order = self._create_order(status="processing")
        with patch("orders.services._order_status_email.enqueue_order_cancelled") as mock_cancel:
            result = self.service.cancel(order, reason="Klant belde af")
        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
        mock_cancel.assert_called_once_with(order)
        self.assertTrue(result["email_sent"])

    def test_cancel_notify_customer_false_suppresses_email(self) -> None:
        """notify_customer=False annuleert wel, geen mail, email_sent=False."""
        order = self._create_order(status="processing")
        with patch("orders.services._order_status_email.enqueue_order_cancelled") as mock_cancel:
            result = self.service.cancel(order, notify_customer=False)
        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
        self.assertTrue(result["cancelled"])
        mock_cancel.assert_not_called()
        self.assertFalse(result["email_sent"])

    @patch("payments.services.PaymentService")
    def test_cancel_with_refund(self, mock_payment_svc_class: Any) -> None:
        """Cancel with refund flag refunds the paid payment."""
        order = self._create_order(status="processing", payment_method="mollie")
        Payment.objects.create(
            order=order,
            amount=Decimal("25.00"),
            status="paid",
            mollie_payment_id="tr_test",
            paid_at=timezone.now(),
        )

        mock_svc = mock_payment_svc_class.return_value
        result = self.service.cancel(order, refund=True, reason="Klant wil niet meer")

        self.assertTrue(result["cancelled"])
        self.assertTrue(result["refunded"])
        mock_svc.create_refund.assert_called_once()

    def test_cancel_with_refund_no_paid_payment_raises(self) -> None:
        """ADR-0002 R2 fail-closed: refund=True zonder paid Mollie-payment raises."""
        order = self._create_order(status="processing")
        with self.assertRaises(ValueError) as ctx:
            self.service.cancel(order, refund=True)
        self.assertIn("Refund niet mogelijk", str(ctx.exception))
        order.refresh_from_db()
        # Order is niet geannuleerd: de guard sluit vóór de transition.
        self.assertEqual(order.status, "processing")


class RefundedAtTests(TestCase):
    """Tests for refunded_at timestamp and is_refunded property."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Refund Test", email="refund@test.nl"
        )
        self.location = PickupLocation.objects.create(
            name="Winkel Refund", type="shop", is_active=True, tenant=self.tenant
        )
        self.service = OrderCancelService()

    def _create_order(self, status: str = "processing", payment_method: str = "cod") -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            payment_method=payment_method,
            order_date=timezone.now(),
            total=Decimal("25.00"),
            pickup_date=date(2026, 3, 15),
            pickup_location=self.location,
        )

    @patch("payments.services.PaymentService")
    def test_cancel_with_refund_does_not_set_refunded_at_directly(
        self, mock_payment_svc_class: Any
    ) -> None:
        """Optie B (COMMIT_3): refunded_at wordt door de webhook-handler gezet, niet door cancel."""
        order = self._create_order(status="processing", payment_method="mollie")
        Payment.objects.create(
            order=order,
            amount=Decimal("25.00"),
            status="paid",
            mollie_payment_id="tr_refund_test",
            paid_at=timezone.now(),
        )

        self.service.cancel(order, refund=True, reason="Klant wil geld terug")

        order.refresh_from_db()
        # Niet meer hier gezet; volgt pas op Mollie's terminal status-overgang.
        self.assertIsNone(order.refunded_at)

    def test_cancel_without_refund_leaves_refunded_at_none(self) -> None:
        """Cancel with refund=False leaves refunded_at as None."""
        order = self._create_order(status="processing")
        self.service.cancel(order, refund=False)

        order.refresh_from_db()
        self.assertIsNone(order.refunded_at)

    def test_cancel_with_refund_no_paid_payment_raises_and_leaves_refunded_at_none(self) -> None:
        """Refund=True zonder paid payment: ValueError, geen state-changes."""
        order = self._create_order(status="processing")
        with self.assertRaises(ValueError):
            self.service.cancel(order, refund=True)

        order.refresh_from_db()
        self.assertIsNone(order.refunded_at)

    def test_is_refunded_true_when_refunded_at_set(self) -> None:
        """is_refunded returns True when refunded_at is set."""
        order = self._create_order(status="processing")
        order.refunded_at = timezone.now()
        self.assertTrue(order.is_refunded)

    def test_is_refunded_false_when_refunded_at_none(self) -> None:
        """is_refunded returns False when refunded_at is None."""
        order = self._create_order(status="processing")
        self.assertFalse(order.is_refunded)


class CancelReasonViewTests(TestCase):
    """Tests for cancellation reason through views."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.client = Client()
        self.user = User.objects.create_user(
            username="staffuser_cancel", password="testpass123", is_staff=True
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="staffuser_cancel", password="testpass123")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Test Cancel", email="cancel@test.nl"
        )
        self.location = PickupLocation.objects.create(
            name="Winkel Cancel", type="shop", is_active=True, tenant=self.tenant
        )

    def _create_order(self, status: str = "processing") -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            payment_method="cod",
            order_date=timezone.now(),
            total=Decimal("25.00"),
            pickup_date=date(2026, 3, 15),
            pickup_location=self.location,
        )

    def test_cancel_view_with_reason(self) -> None:
        """Cancel via view stores reason on order and redirects naar detail."""
        order = self._create_order()
        url = reverse("orders:cancel_order", kwargs={"order_id": order.id})
        response = self.client.post(url, {"reason": "Klant belde af"})

        self.assertEqual(response.status_code, 302)
        self.assertIn(
            reverse("orders:detail", kwargs={"order_id": order.id}),
            str(response.headers.get("Location", "")),
        )
        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
        self.assertEqual(order.cancellation_reason, "Klant belde af")

        log = OrderStatusLog.objects.filter(order=order, new_status="cancelled").first()
        self.assertIsNotNone(log)
        assert log is not None
        self.assertEqual(log.reason, "Klant belde af")

    def test_cancel_view_without_reason(self) -> None:
        """Cancel via view without reason werkt (optioneel veld)."""
        order = self._create_order()
        url = reverse("orders:cancel_order", kwargs={"order_id": order.id})
        response = self.client.post(url, {})

        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
        self.assertEqual(order.cancellation_reason, "")

    def test_status_update_to_cancelled_is_blocked(self) -> None:
        """De statusdropdown mag NIET naar cancelled leiden (parallel-route weg)."""
        order = self._create_order()
        url = reverse("orders:update_status", kwargs={"order_id": order.id})
        response = self.client.post(
            url,
            {"new_status": "cancelled", "cancellation_reason": "Product niet op voorraad"},
        )

        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        # Order blijft op processing — annuleren loopt via de annuleer-modal.
        self.assertEqual(order.status, "processing")
        self.assertFalse(
            OrderStatusLog.objects.filter(order=order, new_status="cancelled").exists()
        )

    def test_status_update_to_cancelled_blocked_without_reason(self) -> None:
        """update_status met new_status=cancelled blokkeert ongeacht reden."""
        order = self._create_order()
        url = reverse("orders:update_status", kwargs={"order_id": order.id})
        response = self.client.post(url, {"new_status": "cancelled"})

        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.status, "processing")

    @patch("orders.services._order_status_email.enqueue_order_cancelled")
    def test_cancellation_email_includes_reason(self, mock_enqueue: Any) -> None:
        """Annulering enqueuet de mail (queue sinds C7b) en order heeft reason."""
        order = self._create_order()
        url = reverse("orders:cancel_order", kwargs={"order_id": order.id})
        self.client.post(url, {"reason": "Klant verhuisd"})

        order.refresh_from_db()
        self.assertEqual(order.cancellation_reason, "Klant verhuisd")
        mock_enqueue.assert_called_once_with(order)


class CancelViewRefundFlowTests(TestCase):
    """View-tests voor de annuleer-modal met refund-checkbox."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.client = Client()
        self.user = User.objects.create_user(
            username="staffuser_refund", password="testpass123", is_staff=True
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="staffuser_refund", password="testpass123")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Refund View", email="rv@test.nl"
        )
        self.location = PickupLocation.objects.create(
            name="Winkel RV", type="shop", is_active=True, tenant=self.tenant
        )

    def _create_order_with_paid_mollie(self) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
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
            mollie_payment_id="tr_view_test",
            paid_at=timezone.now(),
        )
        return order

    @patch("payments.services.PaymentService")
    def test_cancel_view_with_refund_success_redirects(self, mock_svc_class: Any) -> None:
        """refund=true op order met paid Mollie-payment: 302 redirect naar detail."""
        order = self._create_order_with_paid_mollie()
        url = reverse("orders:cancel_order", kwargs={"order_id": order.id})

        response = self.client.post(url, {"reason": "test", "refund": "true"})

        self.assertEqual(response.status_code, 302)
        self.assertIn(
            reverse("orders:detail", kwargs={"order_id": order.id}),
            str(response.headers.get("Location", "")),
        )
        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
        mock_svc_class.return_value.create_refund.assert_called_once()

    def test_cancel_view_refund_without_paid_mollie_payment_validation_error(self) -> None:
        """refund=true op order zonder Mollie-payment: form invalid, order blijft."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="cod",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            pickup_date=date(2026, 3, 15),
            pickup_location=self.location,
        )
        url = reverse("orders:cancel_order", kwargs={"order_id": order.id})

        response = self.client.post(url, {"refund": "true"})

        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.status, "processing")

    def test_cancel_view_get_returns_405(self) -> None:
        """GET op cancel_order: 405 Method Not Allowed."""
        order = self._create_order_with_paid_mollie()
        url = reverse("orders:cancel_order", kwargs={"order_id": order.id})

        response = self.client.get(url)

        self.assertEqual(response.status_code, 405)

    def test_cancel_view_other_tenant_returns_404(self) -> None:
        """Cancel_order voor een tenant-vreemde order: 404 via for_tenant filter."""
        from products.models import PriceCategory

        other_tenant = Tenant.objects.create(
            name="Andere bakkerij", domain="andere.nl", slug="andere"
        )
        # Customer.save() resolved automatisch naar PriceCategory met slug='retail';
        # aanmaken voorkomt een DoesNotExist tijdens setup van het misbruikscenario.
        PriceCategory.objects.create(
            tenant=other_tenant, name="Retail", slug="retail", is_default=True
        )
        other_customer = Customer.objects.create(
            tenant=other_tenant, name="Andere", email="andere@test.nl"
        )
        other_location = PickupLocation.objects.create(
            name="Andere Winkel", type="shop", is_active=True, tenant=other_tenant
        )
        other_order = Order.objects.create(
            tenant=other_tenant,
            customer=other_customer,
            status="processing",
            payment_method="cod",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            pickup_date=date(2026, 3, 15),
            pickup_location=other_location,
        )
        url = reverse("orders:cancel_order", kwargs={"order_id": other_order.id})

        response = self.client.post(url, {})

        self.assertEqual(response.status_code, 404)
