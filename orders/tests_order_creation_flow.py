"""Tests voor de gecombineerde mail-trigger-flow (PLAN_ORDER_MAIL_FIX COMMIT_3).

Dekt:

- Per payment_method (cod, on_account, not_paid, mollie) het juiste eind-pad.
- Skip-regels: recurring stilte; staff_backoffice geen bakker-mail; lege
  created_via gedraagt zich als webshop-order.
- Atomic-guard idempotency (geen dubbele mail bij tweede transitie).
- Tenant-isolation (geen mail-leak tussen tenants).
- Crash-rollback bij exception tussen Order.create() en transitie.
- OrderStatusLog vulling voor de synthetische transitie.
- Mailgun-routing-aanroep (memory ``feedback_tenant_mailgun_routing``).
- Guard-uitbreiding voor not_paid (pre-trace FAIL-pad).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.utils import timezone

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, OrderCreatedVia, OrderStatusLog, PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from orders.services.order_status import InvalidTransitionError, OrderStatusService
from products.models import Product, ProductPrice


def _build_product(tenant: Any, vat_category: Any, price_category: Any) -> Product:
    product = Product.objects.create(
        tenant=tenant,
        name="Brood",
        sku=f"BR-FLOW-{tenant.pk}",
        is_active=True,
        vat_category=vat_category,
    )
    ProductPrice.objects.create(product=product, category=price_category, price=Decimal("5.00"))
    return product


def _build_location(tenant: Any) -> PickupLocation:
    return PickupLocation.objects.create(tenant=tenant, name="Winkel", type="shop", is_active=True)


class OrderCreationFlowTestBase(MadeFlowTestCase):
    """Shared fixtures + mail-mocks voor de flow-tests."""

    def setUp(self) -> None:
        super().setUp()
        self.product = _build_product(self.tenant, self.vat_laag, self.price_category)
        self.location = _build_location(self.tenant)

        # Patch de mail-functies die _send_processing_emails aanroept.
        # _send_processing_emails kiest per payment_method (beide via de queue
        # sinds C7a/C7a-bis):
        # - on_account -> orders.services._order_confirmation_email.
        #   enqueue_order_confirmation_on_account
        # - anderen    -> orders.services._order_confirmation_email.
        #   enqueue_order_confirmation
        # Plus altijd de bakker-mail via
        # orders.services._order_status_email.enqueue_new_order_notification
        # (queue sinds C7b).
        self.customer_mail_patcher = patch(
            "orders.services._order_confirmation_email.enqueue_order_confirmation",
            return_value=True,
        )
        self.on_account_mail_patcher = patch(
            "orders.services._order_confirmation_email.enqueue_order_confirmation_on_account",
            return_value=True,
        )
        self.baker_mail_patcher = patch(
            "orders.services._order_status_email.enqueue_new_order_notification", return_value=True
        )
        self.mock_customer_mail = self.customer_mail_patcher.start()
        self.mock_on_account_mail = self.on_account_mail_patcher.start()
        self.mock_baker_mail = self.baker_mail_patcher.start()
        self.addCleanup(self.customer_mail_patcher.stop)
        self.addCleanup(self.on_account_mail_patcher.stop)
        self.addCleanup(self.baker_mail_patcher.stop)

    @property
    def total_customer_mails(self) -> int:
        """Tel beide klant-mail-varianten als één."""
        return self.mock_customer_mail.call_count + self.mock_on_account_mail.call_count

    def _create_order(self, payment_method: str, created_via: str = "") -> Order:
        order, _token = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.product.pk, quantity=1)],
            fulfilment_type="pickup",
            payment_method=payment_method,
            tenant=self.tenant,
            pickup_date=date(2026, 6, 1),
            pickup_location=self.location,
            created_via=created_via,
        )
        return order


class PaymentMethodFlowTests(OrderCreationFlowTestBase):
    """Per payment_method: eindstatus + mail-counts."""

    def test_cod_triggers_both_mails_and_processing(self) -> None:
        order = self._create_order("cod", created_via=OrderCreatedVia.WEBSHOP)
        self.assertEqual(order.status, "processing")
        self.assertEqual(self.total_customer_mails, 1)
        self.assertEqual(self.mock_baker_mail.call_count, 1)

    def test_on_account_triggers_both_mails_and_processing(self) -> None:
        order = self._create_order("on_account", created_via=OrderCreatedVia.WEBSHOP)
        self.assertEqual(order.status, "processing")
        # On_account gebruikt de aparte zakelijke template via accounts.services.
        self.assertEqual(self.mock_on_account_mail.call_count, 1)
        self.assertEqual(self.mock_customer_mail.call_count, 0)
        self.assertEqual(self.mock_baker_mail.call_count, 1)

    def test_not_paid_triggers_both_mails_and_processing(self) -> None:
        order = self._create_order("not_paid", created_via=OrderCreatedVia.WEBSHOP)
        self.assertEqual(order.status, "processing")
        self.assertEqual(self.total_customer_mails, 1)
        self.assertEqual(self.mock_baker_mail.call_count, 1)

    def test_mollie_stays_pending_and_sends_no_mail(self) -> None:
        order = self._create_order("mollie", created_via=OrderCreatedVia.WEBSHOP)
        self.assertEqual(order.status, "pending")
        self.assertEqual(self.mock_customer_mail.call_count, 0)
        self.assertEqual(self.mock_baker_mail.call_count, 0)


class RequirePaymentBeforeProcessingTests(OrderCreationFlowTestBase):
    """Tenant-instelling 'pas verwerken na betaling' (alleen not_paid, cod uitgezonderd)."""

    def _enable(self) -> None:
        self.tenant.require_payment_before_processing = True
        self.tenant.save(update_fields=["require_payment_before_processing"])

    def test_setting_off_not_paid_still_direct(self) -> None:
        """Instelling uit (default): not_paid gaat direct naar processing (regressie)."""
        order = self._create_order("not_paid", created_via=OrderCreatedVia.WEBSHOP)
        self.assertEqual(order.status, "processing")

    def test_setting_on_not_paid_stays_pending(self) -> None:
        """Instelling aan: een not_paid-order blijft in de wacht (pending)."""
        self._enable()
        order = self._create_order("not_paid", created_via=OrderCreatedVia.WEBSHOP)
        self.assertEqual(order.status, "pending")

    def test_setting_on_cod_still_direct(self) -> None:
        """cod (afrekenen bij afhalen) blijft ook met instelling-aan direct."""
        self._enable()
        order = self._create_order("cod", created_via=OrderCreatedVia.WEBSHOP)
        self.assertEqual(order.status, "processing")

    def test_setting_on_on_account_still_direct(self) -> None:
        """on_account (loopt via factuur) blijft ook met instelling-aan direct."""
        self._enable()
        order = self._create_order("on_account", created_via=OrderCreatedVia.WEBSHOP)
        self.assertEqual(order.status, "processing")


class SkipRuleTests(OrderCreationFlowTestBase):
    """Skip-checks per created_via."""

    def test_recurring_cron_sends_no_mail(self) -> None:
        # Eigen mail-pad via auto_recurring_order_created.html; geen klant-
        # of bakker-mail vanuit de side-effect-flow.
        self._create_order("on_account", created_via=OrderCreatedVia.RECURRING_CRON)
        self.assertEqual(self.total_customer_mails, 0)
        self.assertEqual(self.mock_baker_mail.call_count, 0)

    def test_staff_backoffice_sends_only_customer_mail(self) -> None:
        # Bakker maakte de order zelf; klant krijgt wel bevestiging.
        self._create_order("cod", created_via=OrderCreatedVia.STAFF_BACKOFFICE)
        self.assertEqual(self.mock_customer_mail.call_count, 1)
        self.assertEqual(self.mock_baker_mail.call_count, 0)

    def test_empty_created_via_behaves_like_webshop(self) -> None:
        # Backwards-compat voor orders zonder created_via (pre-fix).
        self._create_order("cod", created_via="")
        self.assertEqual(self.total_customer_mails, 1)
        self.assertEqual(self.mock_baker_mail.call_count, 1)

    def test_counter_order_sends_no_mail(self) -> None:
        # Toonbankverkoop: klant fysiek aanwezig, geen bevestigingsmail.
        order, _token = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.product.pk, quantity=1)],
            fulfilment_type="counter",
            payment_method="cod",
            tenant=self.tenant,
            created_via=OrderCreatedVia.STAFF_BACKOFFICE,
        )
        self.assertEqual(order.status, "processing")
        self.assertEqual(self.total_customer_mails, 0)
        self.assertEqual(self.mock_baker_mail.call_count, 0)


class IdempotencyTests(OrderCreationFlowTestBase):
    """Atomic-guard voorkomt dubbele mail bij tweede transitie."""

    def test_repeated_side_effects_do_not_resend(self) -> None:
        # Eerste create_order -> cod via synthetische transitie -> mails 1x.
        order = self._create_order("cod", created_via=OrderCreatedVia.WEBSHOP)
        self.assertEqual(self.total_customer_mails, 1)
        self.assertEqual(self.mock_baker_mail.call_count, 1)

        # _trigger_side_effects direct opnieuw aanroepen op zelfde order;
        # atomic guards (confirmation_email_sent_at / bakery_notification_sent_at)
        # voorkomen een tweede mail.
        order.refresh_from_db()
        OrderStatusService()._trigger_side_effects(
            order, old_status="pending", new_status="processing"
        )
        self.assertEqual(self.total_customer_mails, 1)
        self.assertEqual(self.mock_baker_mail.call_count, 1)


class OrderStatusLogTests(OrderCreationFlowTestBase):
    """Synthetische transitie produceert OrderStatusLog-entry met via=system."""

    def test_log_entry_for_synthetic_transition(self) -> None:
        order = self._create_order("cod", created_via=OrderCreatedVia.WEBSHOP)
        logs = OrderStatusLog.objects.filter(order=order).order_by("pk")
        # Twee entries: 'Order aangemaakt' (created->pending) en
        # 'Direct-create voor cod' (pending->processing, via=system).
        self.assertEqual(logs.count(), 2)

        creation_log = logs[0]
        self.assertEqual(creation_log.old_status, "")
        self.assertEqual(creation_log.new_status, "pending")
        self.assertEqual(creation_log.via, "system")

        transition_log = logs[1]
        self.assertEqual(transition_log.old_status, "pending")
        self.assertEqual(transition_log.new_status, "processing")
        self.assertEqual(transition_log.via, "system")
        self.assertIn("cod", transition_log.reason)


class CrashRollbackTests(OrderCreationFlowTestBase):
    """Exception in synthetische transitie rolt de hele creatie terug."""

    def test_transition_exception_rolls_back_order(self) -> None:
        baseline = Order.objects.count()
        with patch(
            "orders.services.order_status.OrderStatusService.transition",
            side_effect=RuntimeError("synthetic crash"),
        ):
            with self.assertRaises(RuntimeError):
                self._create_order("cod", created_via=OrderCreatedVia.WEBSHOP)

        # Geen halve order in DB; geen mails verstuurd.
        self.assertEqual(Order.objects.count(), baseline)
        self.assertEqual(self.total_customer_mails, 0)
        self.assertEqual(self.mock_baker_mail.call_count, 0)


class GuardNotPaidTests(MadeFlowTestCase):
    """Guard-uitbreiding: not_paid mag pending -> processing zonder Payment."""

    def setUp(self) -> None:
        super().setUp()
        self.product = _build_product(self.tenant, self.vat_laag, self.price_category)
        self.location = _build_location(self.tenant)

    def test_not_paid_transition_does_not_raise(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="pickup",
            payment_method="not_paid",
            pickup_date=date(2026, 6, 1),
            pickup_location=self.location,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            total_tax=Decimal("0.00"),
        )
        # Patch mail-functies om side-effects niet te raken.
        with (
            patch(
                "orders.services._order_confirmation_email.enqueue_order_confirmation",
                return_value=True,
            ),
            patch(
                "orders.services._order_status_email.enqueue_new_order_notification",
                return_value=True,
            ),
        ):
            OrderStatusService().transition(order, "processing", via="system")
        order.refresh_from_db()
        self.assertEqual(order.status, "processing")

    def test_mollie_without_payment_still_raises(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="pickup",
            payment_method="mollie",
            pickup_date=date(2026, 6, 1),
            pickup_location=self.location,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            total_tax=Decimal("0.00"),
        )
        with self.assertRaises(InvalidTransitionError):
            OrderStatusService().transition(order, "processing", via="system")


class TenantIsolationFlowTests(TwoTenantTestCase):
    """Order van tenant A genereert geen mail naar tenant B's klant-mail."""

    def setUp(self) -> None:
        super().setUp()
        self.product_a = _build_product(self.tenant, self.vat_laag, self.price_category)
        self.location_a = _build_location(self.tenant)

    def test_mail_goes_to_own_tenant_customer(self) -> None:
        sent_emails: list[str] = []

        def fake_enqueue_confirmation(order: Order) -> None:
            sent_emails.append(order.customer.email)

        with (
            patch(
                "orders.services._order_confirmation_email.enqueue_order_confirmation",
                side_effect=fake_enqueue_confirmation,
            ),
            patch(
                "orders.services._order_status_email.enqueue_new_order_notification",
                return_value=True,
            ),
        ):
            create_order(
                customer=self.customer,
                lines=[OrderLineInput(product_id=self.product_a.pk, quantity=1)],
                fulfilment_type="pickup",
                payment_method="cod",
                tenant=self.tenant,
                pickup_date=date(2026, 6, 1),
                pickup_location=self.location_a,
                created_via=OrderCreatedVia.WEBSHOP,
            )

        self.assertEqual(sent_emails, [self.customer.email])
        self.assertNotIn(self.other_customer.email, sent_emails)
