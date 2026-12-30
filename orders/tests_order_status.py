"""Tests for OrderStatusService."""

from __future__ import annotations

import importlib
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import patch

from django.apps import apps as global_apps
from django.test import TestCase
from django.utils import timezone

from core.models import Tenant
from customers.models import Customer
from orders.models import DailyRevenue, Order, OrderStatusLog, PickupLocation
from orders.services.order_status import (
    InvalidTransitionError,
    OrderStatusService,
)
from payments.models import Payment
from production.models import ProductionBatch
from products.models import Product, VatCategory


class OrderStatusServiceTestBase(TestCase):
    """Base test class with common setup."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            email="test@example.com",
        )
        self.location = PickupLocation.objects.create(
            name="Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )
        self.service = OrderStatusService()

    def create_order(
        self,
        status: str = "pending",
        payment_method: str = "mollie",
        pickup_date: date | None = None,
        pickup_location: PickupLocation | None = None,
    ) -> Order:
        """Helper to create a test order."""
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            payment_method=payment_method,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            pickup_date=pickup_date,
            pickup_location=pickup_location,
        )


class TransitionValidTests(OrderStatusServiceTestBase):
    """Tests for valid status transitions."""

    def test_valid_transition_pending_to_processing(self) -> None:
        """Pending order with cod payment can transition to processing."""
        order = self.create_order(status="pending", payment_method="cod")

        result = self.service.transition(order, "processing")

        self.assertEqual(result.status, "processing")
        order.refresh_from_db()
        self.assertEqual(order.status, "processing")

    def test_valid_transition_processing_to_ready_pickup(self) -> None:
        """Processing order can transition to ready_pickup."""
        order = self.create_order(status="processing", payment_method="cod")

        result = self.service.transition(order, "ready_pickup")

        self.assertEqual(result.status, "ready_pickup")
        order.refresh_from_db()
        self.assertEqual(order.status, "ready_pickup")


class TransitionInvalidTests(OrderStatusServiceTestBase):
    """Tests for invalid status transitions."""

    def test_invalid_transition_raises(self) -> None:
        """Direct transition from pending to completed raises InvalidTransitionError."""
        order = self.create_order(status="pending", payment_method="cod")

        with self.assertRaises(InvalidTransitionError) as ctx:
            self.service.transition(order, "completed")

        self.assertIn("pending", str(ctx.exception))
        self.assertIn("completed", str(ctx.exception))

    def test_cancelled_is_terminal(self) -> None:
        """No transition is possible from cancelled status."""
        order = self.create_order(status="cancelled", payment_method="cod")

        for target_status in ["pending", "processing", "completed"]:
            with self.assertRaises(InvalidTransitionError):
                self.service.transition(order, target_status)


class AuditLogTests(OrderStatusServiceTestBase):
    """Tests for audit log creation."""

    def test_transition_creates_audit_log(self) -> None:
        """Transition creates OrderStatusLog with correct fields."""
        order = self.create_order(status="pending", payment_method="cod")

        self.service.transition(
            order, "processing", actor=None, reason="Test reason", via="backoffice"
        )

        logs = OrderStatusLog.objects.filter(order=order)
        self.assertEqual(logs.count(), 1)

        log = logs.first()
        assert log is not None
        self.assertEqual(log.old_status, "pending")
        self.assertEqual(log.new_status, "processing")
        self.assertEqual(log.reason, "Test reason")
        self.assertEqual(log.via, "backoffice")
        self.assertIsNone(log.actor)


class GuardTests(OrderStatusServiceTestBase):
    """Tests for transition guards."""

    def test_guard_pending_to_processing_without_payment_cod_allowed(self) -> None:
        """COD orders can transition to processing without payment."""
        order = self.create_order(status="pending", payment_method="cod")

        # No payments, but COD is allowed
        result = self.service.transition(order, "processing")
        self.assertEqual(result.status, "processing")

    def test_guard_pending_to_processing_without_payment_mollie_blocked(self) -> None:
        """Mollie orders without paid payment cannot transition to processing."""
        order = self.create_order(status="pending", payment_method="mollie")

        with self.assertRaises(InvalidTransitionError) as ctx:
            self.service.transition(order, "processing")

        self.assertIn("no paid payment", str(ctx.exception))

    def test_guard_pending_to_processing_with_paid_payment(self) -> None:
        """Mollie orders with paid payment can transition to processing."""
        order = self.create_order(status="pending", payment_method="mollie")
        Payment.objects.create(
            order=order,
            amount=Decimal("10.00"),
            status="paid",
        )

        result = self.service.transition(order, "processing")
        self.assertEqual(result.status, "processing")

    def test_guard_bijbetaling_alleen_activeert_niet(self) -> None:
        """BakteamROOD okt 2026 (BTR-2026-0001): een betaalde bijbetaling op een
        onbetaalde bestelling zet hem niet in productie."""
        order = self.create_order(status="pending", payment_method="mollie")
        Payment.objects.create(
            order=order,
            amount=Decimal("5.00"),
            status="paid",
            purpose=Payment.PURPOSE_MODIFICATION,
        )

        with self.assertRaises(InvalidTransitionError):
            self.service.transition(order, "processing")
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")

    def test_guard_contant_verschil_bij_ophalen_activeert_wel(self) -> None:
        """Koude blik 22 okt: een wijziging onder de online-grens ("verschil contant
        bij ophalen") verhoogt het totaal boven de betaalde bestelling. Die moet
        gewoon in productie; het verschil wordt aan de balie geind."""
        order = self.create_order(status="pending", payment_method="mollie")
        Payment.objects.create(order=order, amount=Decimal("10.00"), status="paid")
        Order.objects.filter(pk=order.pk).update(total=Decimal("13.50"))
        order.refresh_from_db()

        self.assertEqual(self.service.transition(order, "processing").status, "processing")

    def test_guard_bestelling_plus_bijbetaling_activeert(self) -> None:
        """Een betaalde bestellingsbetaling activeert, ook met een bijbetaling ernaast."""
        order = self.create_order(status="pending", payment_method="mollie")
        Payment.objects.create(order=order, amount=Decimal("10.00"), status="paid")
        Payment.objects.create(
            order=order,
            amount=Decimal("3.00"),
            status="paid",
            purpose=Payment.PURPOSE_MODIFICATION,
        )

        self.assertEqual(self.service.transition(order, "processing").status, "processing")

    def test_guard_niet_betaalde_payments_tellen_niet(self) -> None:
        order = self.create_order(status="pending", payment_method="mollie")
        Payment.objects.create(order=order, amount=Decimal("10.00"), status="pending")
        Payment.objects.create(order=order, amount=Decimal("10.00"), status="expired")

        with self.assertRaises(InvalidTransitionError):
            self.service.transition(order, "processing")

    def test_guard_cancel_with_locked_batch_blocked(self) -> None:
        """Cannot cancel order if it belongs to a locked production batch."""
        pickup_date = date(2026, 3, 15)
        order = self.create_order(
            status="processing",
            payment_method="cod",
            pickup_date=pickup_date,
            pickup_location=self.location,
        )

        # Create locked batch for this date/location
        ProductionBatch.objects.create(
            tenant=self.tenant,
            pickup_date=pickup_date,
            pickup_location=self.location,
            is_locked=True,
            locked_at=timezone.now(),
        )

        with self.assertRaises(InvalidTransitionError) as ctx:
            self.service.transition(order, "cancelled")

        self.assertIn("locked production batch", str(ctx.exception))

    def test_guard_cancel_without_locked_batch_allowed(self) -> None:
        """Can cancel order if batch is not locked."""
        pickup_date = date(2026, 3, 15)
        order = self.create_order(
            status="processing",
            payment_method="cod",
            pickup_date=pickup_date,
            pickup_location=self.location,
        )

        # Create unlocked batch
        ProductionBatch.objects.create(
            tenant=self.tenant,
            pickup_date=pickup_date,
            pickup_location=self.location,
            is_locked=False,
        )

        result = self.service.transition(order, "cancelled")
        self.assertEqual(result.status, "cancelled")


class OrderCreateInitialStatusTests(TestCase):
    """Tests for initial status assignment via OrderStatusService in order creation."""

    def setUp(self) -> None:
        from products.models import PriceCategory, ProductPrice

        self.tenant = Tenant.load()
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            email="test@example.com",
        )
        self.location = PickupLocation.objects.create(
            name="Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )
        # Create required product setup
        self.vat_category, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            name="BTW Hoog",
            defaults={"rate": Decimal("0.21")},
        )
        self.price_category, _ = PriceCategory.objects.get_or_create(
            slug="retail",
            tenant=self.tenant,
            defaults={"name": "Retail", "display_incl_vat": True},
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Test Product Status",
            sku="TESTSTAT001",
            is_active=True,
            vat_category=self.vat_category,
        )
        ProductPrice.objects.get_or_create(
            product=self.product,
            category=self.price_category,
            defaults={"price": Decimal("5.00")},
        )

    def test_create_order_cod_gets_processing_status(self) -> None:
        """Order with cod payment method gets 'processing' status."""
        from orders.services.order_create import OrderLineInput, create_order

        order, _ = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.product.id, quantity=1)],
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=date.today(),
            pickup_location=self.location,
            tenant=self.tenant,
        )

        self.assertEqual(order.status, "processing")

    def test_create_order_mollie_gets_pending_status(self) -> None:
        """Order with mollie payment method gets 'pending' status."""
        from orders.services.order_create import OrderLineInput, create_order

        order, _ = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.product.id, quantity=1)],
            fulfilment_type="pickup",
            payment_method="mollie",
            pickup_date=date.today(),
            pickup_location=self.location,
            tenant=self.tenant,
        )

        self.assertEqual(order.status, "pending")

    def test_create_order_on_account_gets_processing_status(self) -> None:
        """Order with on_account payment method gets 'processing' status."""
        from orders.services.order_create import OrderLineInput, create_order

        order, _ = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.product.id, quantity=1)],
            fulfilment_type="pickup",
            payment_method="on_account",
            pickup_date=date.today(),
            pickup_location=self.location,
            tenant=self.tenant,
        )

        self.assertEqual(order.status, "processing")


class ReadyStatusTransitionTests(OrderStatusServiceTestBase):
    """Tests for the 'ready' status transitions."""

    def test_ready_pickup_in_status_choices(self) -> None:
        """'ready_pickup' is a valid STATUS_CHOICES value."""
        values = [v for v, _ in Order.STATUS_CHOICES]
        self.assertIn("ready_pickup", values)

    def test_ready_shipping_in_status_choices(self) -> None:
        """'ready_shipping' is a valid STATUS_CHOICES value."""
        values = [v for v, _ in Order.STATUS_CHOICES]
        self.assertIn("ready_shipping", values)

    def test_processing_to_ready_pickup(self) -> None:
        """Processing order can transition to ready_pickup."""
        order = self.create_order(status="processing", payment_method="cod")
        result = self.service.transition(order, "ready_pickup")
        self.assertEqual(result.status, "ready_pickup")

    def test_processing_to_ready_shipping(self) -> None:
        """Processing order can transition to ready_shipping."""
        order = self.create_order(status="processing", payment_method="cod")
        result = self.service.transition(order, "ready_shipping")
        self.assertEqual(result.status, "ready_shipping")

    def test_processing_to_ready_old_value_blocked(self) -> None:
        """Processing order cannot transition to old 'ready' value."""
        order = self.create_order(status="processing", payment_method="cod")
        with self.assertRaises(InvalidTransitionError):
            self.service.transition(order, "ready")

    def test_ready_pickup_to_completed(self) -> None:
        """Ready-pickup order can transition to completed."""
        order = self.create_order(status="ready_pickup", payment_method="contant")
        result = self.service.transition(order, "completed")
        self.assertEqual(result.status, "completed")

    def test_ready_shipping_to_completed(self) -> None:
        """Ready-shipping order can transition to completed."""
        order = self.create_order(status="ready_shipping", payment_method="contant")
        result = self.service.transition(order, "completed")
        self.assertEqual(result.status, "completed")

    def test_ready_pickup_to_cancelled(self) -> None:
        """Ready-pickup order can transition to cancelled."""
        order = self.create_order(status="ready_pickup", payment_method="cod")
        result = self.service.transition(order, "cancelled")
        self.assertEqual(result.status, "cancelled")

    def test_ready_shipping_to_cancelled(self) -> None:
        """Ready-shipping order can transition to cancelled."""
        order = self.create_order(status="ready_shipping", payment_method="cod")
        result = self.service.transition(order, "cancelled")
        self.assertEqual(result.status, "cancelled")


class RevertToProcessingTests(OrderStatusServiceTestBase):
    """Reverse ready_pickup/ready_shipping -> processing (status terugzetten).

    De edge laat een 'klaar'-order terug naar 'In behandeling' zonder dat er
    een mail, factuur of dagomzet-correctie afgaat. 'Afgerond' (completed)
    blijft terminaal. Puur de matrix-edge; de UI volgt in COMMIT_2.
    """

    def test_ready_pickup_to_processing_allowed(self) -> None:
        """Ready-pickup order kan terug naar processing."""
        order = self.create_order(status="ready_pickup", payment_method="cod")

        result = self.service.transition(order, "processing")

        self.assertEqual(result.status, "processing")
        order.refresh_from_db()
        self.assertEqual(order.status, "processing")

    def test_ready_shipping_to_processing_allowed(self) -> None:
        """Ready-shipping order kan terug naar processing."""
        order = self.create_order(status="ready_shipping", payment_method="cod")

        result = self.service.transition(order, "processing")

        self.assertEqual(result.status, "processing")

    def test_completed_to_processing_still_blocked(self) -> None:
        """Afgerond (completed) blijft terminaal: geen reverse naar processing."""
        order = self.create_order(status="completed", payment_method="cod")

        with self.assertRaises(InvalidTransitionError):
            self.service.transition(order, "processing")

    def test_revert_triggers_no_emails_or_invoice(self) -> None:
        """Reverse stuurt geen confirmation/cancellation-mail en geen factuur.

        Bewijst via mocks dat de side-effect-poorten dicht blijven (niet alleen
        'geen exception'), en positief dat er wel een OrderStatusLog-rij bijkomt.
        """

        order = self.create_order(status="ready_pickup", payment_method="cod")

        with (
            patch(
                "orders.services._order_confirmation_email.enqueue_order_confirmation"
            ) as mock_confirm,
            patch("orders.services._order_status_email.enqueue_order_cancelled") as mock_cancel,
            patch.object(OrderStatusService, "_auto_create_invoice") as mock_invoice,
        ):
            self.service.transition(order, "processing")

        mock_confirm.assert_not_called()
        mock_cancel.assert_not_called()
        mock_invoice.assert_not_called()

        logs = OrderStatusLog.objects.filter(
            order=order, old_status="ready_pickup", new_status="processing"
        )
        self.assertEqual(logs.count(), 1)

    def test_revert_allowed_with_locked_production_batch(self) -> None:
        """Reverse is benigne: geen guard, ook niet bij een vergrendelde batch.

        Anders dan annuleren (dat de order uit de productie haalt) raakt de
        revert de batch niet; bewust geen locked-batch-guard.
        """
        pickup_date = date(2026, 3, 15)
        order = self.create_order(
            status="ready_pickup",
            payment_method="cod",
            pickup_date=pickup_date,
            pickup_location=self.location,
        )
        ProductionBatch.objects.create(
            tenant=self.tenant,
            pickup_date=pickup_date,
            pickup_location=self.location,
            is_locked=True,
            locked_at=timezone.now(),
        )

        result = self.service.transition(order, "processing")

        self.assertEqual(result.status, "processing")

    def test_revert_tenant_isolation(self) -> None:
        """Reverse op tenant A raakt een ready_pickup-order van tenant B niet."""
        from products.models import PriceCategory

        tenant_b = Tenant.objects.create(name="Bakkerij B", slug="bakkerij-b", domain="")
        # Customer.save() wijst automatisch de retail-PriceCategory toe; een
        # vers aangemaakte tenant heeft die nog niet (anders dan Tenant.load()).
        PriceCategory.objects.create(
            tenant=tenant_b, slug="retail", name="Retail", display_incl_vat=True
        )
        customer_b = Customer.objects.create(tenant=tenant_b, name="Klant B", email="b@example.com")
        order_b = Order.objects.create(
            tenant=tenant_b,
            customer=customer_b,
            status="ready_pickup",
            payment_method="cod",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        order_a = self.create_order(status="ready_pickup", payment_method="cod")

        self.service.transition(order_a, "processing")

        order_b.refresh_from_db()
        self.assertEqual(order_b.status, "ready_pickup")
        self.assertFalse(OrderStatusLog.objects.filter(order=order_b).exists())

    def test_status_track_unchanged_processing_stays_done(self) -> None:
        """Read-side: 'In behandeling' blijft 'done' bij een ready_pickup-order.

        De nieuwe reverse-edge maakt de processing-stap niet klikbaar in de
        status-track (geen transition_action_url, state blijft 'done').
        """
        from orders.services.status_track import build_status_track

        order = self.create_order(status="ready_pickup", payment_method="cod")

        track = build_status_track(order, update_status_url="/dummy/")
        processing_step = next(step for step in track if step["value"] == "processing")

        self.assertEqual(processing_step["state"], "done")
        self.assertIsNone(processing_step["transition_action_url"])


class GetAllowedTransitionsTests(TestCase):
    """Tests for get_allowed_transitions."""

    def test_get_allowed_transitions_pending(self) -> None:
        """Pending status has processing, cancelled, failed as allowed transitions."""
        result = OrderStatusService.get_allowed_transitions("pending")
        self.assertEqual(result, ["processing", "cancelled", "failed"])

    def test_get_allowed_transitions_processing(self) -> None:
        """Processing status has ready_pickup, ready_shipping, completed, cancelled, refunded."""
        result = OrderStatusService.get_allowed_transitions("processing")
        self.assertEqual(
            result,
            ["ready_pickup", "ready_shipping", "completed", "cancelled", "refunded"],
        )

    def test_get_allowed_transitions_terminal_cancelled(self) -> None:
        """Cancelled status has no allowed transitions (terminal)."""
        result = OrderStatusService.get_allowed_transitions("cancelled")
        self.assertEqual(result, [])

    def test_get_allowed_transitions_unknown_status(self) -> None:
        """Unknown status returns empty list."""
        result = OrderStatusService.get_allowed_transitions("unknown_status")
        self.assertEqual(result, [])


class NewTransitionTests(OrderStatusServiceTestBase):
    """Tests for transitions added in SYSTEM.md matrix expansion."""

    def test_processing_to_refunded(self) -> None:
        """Processing order can transition to refunded."""
        order = self.create_order(status="processing", payment_method="cod")
        result = self.service.transition(order, "refunded")
        self.assertEqual(result.status, "refunded")

    def test_completed_to_refunded(self) -> None:
        """Completed order can transition to refunded."""
        order = self.create_order(status="completed", payment_method="cod")
        result = self.service.transition(order, "refunded")
        self.assertEqual(result.status, "refunded")

    def test_failed_to_pending(self) -> None:
        """Failed order can transition back to pending."""
        order = self.create_order(status="failed", payment_method="mollie")
        result = self.service.transition(order, "pending")
        self.assertEqual(result.status, "pending")


class SkipAutoInvoiceTests(OrderStatusServiceTestBase):
    """Regressie + opt-in tests voor ``skip_auto_invoice`` op ``transition()``."""

    def test_transition_default_still_calls_auto_create_invoice(self) -> None:
        """Default-transitie roept _auto_create_invoice aan (backward-compat)."""

        order = self.create_order(status="pending", payment_method="cod")
        with patch.object(OrderStatusService, "_auto_create_invoice") as mock_invoice:
            self.service.transition(order, "processing")
        mock_invoice.assert_called_once_with(order)

    def test_transition_with_skip_auto_invoice_does_not_call_invoice(self) -> None:
        """skip_auto_invoice=True overslaat _auto_create_invoice expliciet."""

        order = self.create_order(status="pending", payment_method="cod")
        with patch.object(OrderStatusService, "_auto_create_invoice") as mock_invoice:
            self.service.transition(order, "processing", skip_auto_invoice=True)
        mock_invoice.assert_not_called()


class NotifyCustomerTests(OrderStatusServiceTestBase):
    """Regressie + opt-out tests voor ``notify_customer`` op ``transition()``."""

    def test_cancel_default_sends_cancelled_email(self) -> None:
        """Default annulering enqueuet nog steeds de cancelled-mail (regressie)."""

        order = self.create_order(status="processing", payment_method="cod")
        with patch("orders.services._order_status_email.enqueue_order_cancelled") as mock_cancel:
            self.service.transition(order, "cancelled")
        mock_cancel.assert_called_once_with(order)

    def test_cancel_notify_customer_false_suppresses_cancelled_email(self) -> None:
        """notify_customer=False annuleert wel, maar stuurt GEEN cancelled-mail."""

        order = self.create_order(status="processing", payment_method="cod")
        with patch("orders.services._order_status_email.enqueue_order_cancelled") as mock_cancel:
            self.service.transition(order, "cancelled", notify_customer=False)
        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
        mock_cancel.assert_not_called()

    def test_cancel_notify_customer_false_still_runs_daily_revenue_correction(self) -> None:
        """Onderdrukte mail raakt de dagomzet-correctie niet: die loopt altijd."""

        order = self.create_order(status="processing", payment_method="cod")
        with (
            patch("orders.services._order_status_email.enqueue_order_cancelled"),
            patch.object(OrderStatusService, "_handle_daily_revenue_correction") as mock_correction,
        ):
            self.service.transition(order, "cancelled", notify_customer=False)
        mock_correction.assert_called_once_with(order)

    def test_notify_customer_false_leaves_ready_pickup_email_untouched(self) -> None:
        """notify_customer raakt alleen de cancelled-tak, niet de ready-mail."""

        order = self.create_order(status="processing", payment_method="cod")
        with patch.object(OrderStatusService, "_send_ready_for_pickup_email") as mock_ready:
            self.service.transition(order, "ready_pickup", notify_customer=False)
        mock_ready.assert_called_once_with(order)


class EmailIdempotencyTests(OrderStatusServiceTestBase):
    """Tests for duplicate email prevention on pending -> processing."""

    def test_confirmation_and_notification_sent_once(self) -> None:
        """Normal transition sends exactly 1 confirmation + 1 bakery notification."""
        order = self.create_order(status="pending", payment_method="cod")

        with self.settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            from django.core import mail

            mail.outbox = []
            self.service.transition(order, "processing")

        order.refresh_from_db()
        self.assertIsNotNone(order.confirmation_email_sent_at)
        self.assertIsNotNone(order.bakery_notification_sent_at)

    def test_second_call_does_not_send_duplicate_emails(self) -> None:
        """If sent_at fields are already set, no duplicate emails are sent."""
        order = self.create_order(status="pending", payment_method="cod")

        # First transition sets the sent_at fields
        self.service.transition(order, "processing")
        order.refresh_from_db()
        self.assertIsNotNone(order.confirmation_email_sent_at)
        self.assertIsNotNone(order.bakery_notification_sent_at)

        # Directly call _send_processing_emails again (simulates race condition)
        with self.settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            from django.core import mail

            mail.outbox = []
            self.service._send_processing_emails(order)

        # No emails should have been sent
        self.assertEqual(len(mail.outbox), 0)

    def test_sent_at_fields_set_after_successful_send(self) -> None:
        """confirmation_email_sent_at and bakery_notification_sent_at are set after send."""
        order = self.create_order(status="pending", payment_method="cod")

        self.assertIsNone(order.confirmation_email_sent_at)
        self.assertIsNone(order.bakery_notification_sent_at)

        self.service.transition(order, "processing")
        order.refresh_from_db()

        self.assertIsNotNone(order.confirmation_email_sent_at)
        self.assertIsNotNone(order.bakery_notification_sent_at)

    def test_atomic_guard_prevents_concurrent_sends(self) -> None:
        """Atomic UPDATE ... WHERE sent_at IS NULL prevents concurrent duplicate."""
        order = self.create_order(status="pending", payment_method="cod")

        # Simulate: set the field directly in DB (as if another process did it)
        now = timezone.now()
        Order.objects.filter(pk=order.pk).update(
            confirmation_email_sent_at=now,
            bakery_notification_sent_at=now,
        )

        # Now call _send_processing_emails — should skip both
        with self.settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            from django.core import mail

            mail.outbox = []
            self.service._send_processing_emails(order)

        self.assertEqual(len(mail.outbox), 0)


class IsReadyPropertyTests(TestCase):
    """Tests for Order.is_ready property."""

    tenant: Tenant
    location: PickupLocation
    customer: Customer

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = Tenant.objects.get(pk=1)
        cls.location = PickupLocation.objects.create(name="Test Loc IsReady", tenant=cls.tenant)
        cls.customer = Customer.objects.create(tenant=cls.tenant, name="Test Cust IsReady")

    def _create_order(self, status: str) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            status=status,
            pickup_location=self.location,
            pickup_date=date.today(),
            order_date=timezone.now(),
            customer=self.customer,
            total=Decimal("10.00"),
        )

    def test_ready_pickup_is_ready(self) -> None:
        order = self._create_order(status="ready_pickup")
        self.assertTrue(order.is_ready)

    def test_ready_shipping_is_ready(self) -> None:
        order = self._create_order(status="ready_shipping")
        self.assertTrue(order.is_ready)

    def test_processing_not_ready(self) -> None:
        order = self._create_order(status="processing")
        self.assertFalse(order.is_ready)

    def test_completed_not_ready(self) -> None:
        order = self._create_order(status="completed")
        self.assertFalse(order.is_ready)

    def test_pending_not_ready(self) -> None:
        order = self._create_order(status="pending")
        self.assertFalse(order.is_ready)


class StatusConstantsTests(TestCase):
    """Tests for status constants in core/constants.py."""

    def test_ready_statuses_contains_both(self) -> None:
        from core.constants import READY_STATUSES

        self.assertIn("ready_pickup", READY_STATUSES)
        self.assertIn("ready_shipping", READY_STATUSES)
        self.assertEqual(len(READY_STATUSES), 2)

    def test_production_statuses(self) -> None:
        from core.constants import PRODUCTION_STATUSES

        self.assertIn("processing", PRODUCTION_STATUSES)
        self.assertIn("ready_pickup", PRODUCTION_STATUSES)
        self.assertIn("ready_shipping", PRODUCTION_STATUSES)
        self.assertNotIn("completed", PRODUCTION_STATUSES)

    def test_terminal_statuses(self) -> None:
        from core.constants import TERMINAL_STATUSES

        self.assertIn("cancelled", TERMINAL_STATUSES)
        self.assertIn("refunded", TERMINAL_STATUSES)

    def test_ui_visible_statuses(self) -> None:
        from core.constants import UI_VISIBLE_STATUSES

        self.assertIn("ready_pickup", UI_VISIBLE_STATUSES)
        self.assertIn("ready_shipping", UI_VISIBLE_STATUSES)

    def test_status_labels_has_all_statuses(self) -> None:
        from core.constants import ORDER_STATUSES_VALID, STATUS_LABELS

        for status in ORDER_STATUSES_VALID:
            self.assertIn(status, STATUS_LABELS)

    def test_status_badge_classes_has_all_statuses(self) -> None:
        from core.constants import ORDER_STATUSES_VALID, STATUS_BADGE_CLASSES

        for status in ORDER_STATUSES_VALID:
            self.assertIn(status, STATUS_BADGE_CLASSES)


class TemplateFilterTests(TestCase):
    """Tests for order_tags template filters."""

    def test_status_label_known_status(self) -> None:
        from orders.templatetags.order_tags import status_label

        self.assertEqual(status_label("ready_pickup"), "Klaar voor afhaal")
        self.assertEqual(status_label("ready_shipping"), "Klaar voor verzending")
        self.assertEqual(status_label("processing"), "In behandeling")
        self.assertEqual(status_label("pending"), "Wacht op betaling")
        self.assertEqual(status_label("failed"), "Betaling mislukt")

    def test_status_label_unknown_status(self) -> None:
        from orders.templatetags.order_tags import status_label

        self.assertEqual(status_label("unknown_xyz"), "unknown_xyz")

    def test_status_badge_class_known_status(self) -> None:
        from orders.templatetags.order_tags import status_badge_class

        self.assertEqual(status_badge_class("ready_pickup"), "badge--success-light")
        self.assertEqual(status_badge_class("ready_shipping"), "badge--success-light")
        self.assertEqual(status_badge_class("cancelled"), "badge--danger")

    def test_status_badge_class_unknown_status(self) -> None:
        from orders.templatetags.order_tags import status_badge_class

        self.assertEqual(status_badge_class("unknown_xyz"), "badge--neutral")

    def test_pending_has_correct_label(self) -> None:
        from orders.templatetags.order_tags import status_label

        self.assertEqual(status_label("pending"), "Wacht op betaling")


class CompletedAtTransitionTests(OrderStatusServiceTestBase):
    """OrderStatusService.transition zet completed_at op de geld-binnen-overgang."""

    def test_transition_to_completed_sets_completed_at(self) -> None:
        order = self.create_order(status="processing", payment_method="contant")
        self.assertIsNone(order.completed_at)

        self.service.transition(order, "completed")

        order.refresh_from_db()
        self.assertIsNotNone(order.completed_at)

    def test_non_completed_transition_leaves_completed_at_null(self) -> None:
        order = self.create_order(status="processing", payment_method="cod")

        self.service.transition(order, "ready_pickup")

        order.refresh_from_db()
        self.assertIsNone(order.completed_at)

    def test_refund_does_not_clear_completed_at(self) -> None:
        """Het geld kwam die dag echt binnen; refund is het aparte correctie-pad."""
        order = self.create_order(status="processing", payment_method="contant")
        self.service.transition(order, "completed")
        order.refresh_from_db()
        booked_at = order.completed_at
        self.assertIsNotNone(booked_at)

        self.service.transition(order, "refunded")

        order.refresh_from_db()
        self.assertEqual(order.completed_at, booked_at)


class CompletedAtBackfillTests(OrderStatusServiceTestBase):
    """De overgangs-backfill uit migratie 0063 (geld-binnen-moment uit OrderStatusLog)."""

    def setUp(self) -> None:
        super().setUp()
        self._backfill = importlib.import_module(
            "orders.migrations.0063_order_completed_at"
        ).backfill_completed_at

    def _run(self) -> None:
        self._backfill(global_apps, None)

    def _completed_order(
        self,
        order_date: datetime,
        *,
        daily_revenue: DailyRevenue | None = None,
        with_log: bool = True,
    ) -> Order:
        """Voltooide order zonder completed_at (pre-deploy-staat), met completed-log."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="cod",
            order_date=order_date,
            total=Decimal("10.00"),
            daily_revenue=daily_revenue,
        )
        if with_log:
            OrderStatusLog.objects.create(
                order=order, old_status="processing", new_status="completed", via="system"
            )
        return order

    def _set_completed_log_time(self, order: Order, when: datetime) -> None:
        """Zet created_at van de laatste completed-log expliciet (auto_now_add omzeilen)."""
        log = OrderStatusLog.objects.filter(order=order, new_status="completed").latest(
            "created_at"
        )
        OrderStatusLog.objects.filter(pk=log.pk).update(created_at=when)

    def test_backfill_fills_window_order_with_last_log_time(self) -> None:
        order = self._completed_order(timezone.make_aware(datetime(2026, 6, 10, 9, 0)))
        # Geef de eerste completed-log een vroege tijd, voeg een latere overgang toe:
        # de backfill moet de LAATSTE completed-log pakken (niet de Meta-ordering-eerste).
        self._set_completed_log_time(order, timezone.make_aware(datetime(2026, 6, 10, 8, 0)))
        late = timezone.make_aware(datetime(2026, 6, 10, 16, 0))
        late_log = OrderStatusLog.objects.create(
            order=order, old_status="ready_pickup", new_status="completed", via="system"
        )
        OrderStatusLog.objects.filter(pk=late_log.pk).update(created_at=late)

        self._run()

        order.refresh_from_db()
        self.assertEqual(order.completed_at, late)

    def test_backfill_skips_pre_cutover_history(self) -> None:
        order = self._completed_order(timezone.make_aware(datetime(2026, 6, 1, 12, 0)))

        self._run()

        order.refresh_from_db()
        self.assertIsNone(order.completed_at)

    def test_backfill_skips_already_booked_order(self) -> None:
        dr = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 6, 10),
            order_count=1,
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("10.00"),
        )
        order = self._completed_order(
            timezone.make_aware(datetime(2026, 6, 10, 12, 0)), daily_revenue=dr
        )

        self._run()

        order.refresh_from_db()
        self.assertIsNone(order.completed_at)

    def test_backfill_is_idempotent(self) -> None:
        order = self._completed_order(timezone.make_aware(datetime(2026, 6, 10, 9, 0)))
        self._set_completed_log_time(order, timezone.make_aware(datetime(2026, 6, 10, 10, 0)))

        self._run()
        order.refresh_from_db()
        first = order.completed_at

        self._run()  # tweede keer: completed_at__isnull=True filtert hem nu weg
        order.refresh_from_db()
        self.assertEqual(order.completed_at, first)

    def test_backfill_no_log_leaves_null_no_crash(self) -> None:
        order = self._completed_order(
            timezone.make_aware(datetime(2026, 6, 10, 12, 0)), with_log=False
        )

        self._run()

        order.refresh_from_db()
        self.assertIsNone(order.completed_at)
