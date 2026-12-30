"""End-to-end tests voor generate_recurring_orders command + generate_due_order service."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import MagicMock, patch

from django.core import mail
from django.core.management import call_command
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from products.models import PriceCategory, Product, ProductPrice, VatCategory
from recurring_orders.models import OrderSchedule, ScheduleOrderLink
from recurring_orders.services import generate_due_order


def _make_product(
    tenant: Tenant, vat_cat: VatCategory, price_cat: PriceCategory, *, name: str = "Brood"
) -> Product:
    product = Product.objects.create(
        tenant=tenant,
        name=name,
        vat_category=vat_cat,
        is_active=True,
    )
    ProductPrice.objects.create(
        product=product,
        category=price_cat,
        price=Decimal("5.00"),
    )
    return product


def _make_pickup_location(tenant: Tenant) -> PickupLocation:
    return PickupLocation.objects.create(
        tenant=tenant,
        name="Bakkerij",
        address="Teststraat 1, 1234 AB Teststad",
    )


def _make_template_order(
    tenant: Tenant,
    customer: Customer,
    product: Product,
    location: PickupLocation,
    *,
    fulfilment: str = "pickup",
) -> Order:
    order = Order.objects.create(
        tenant=tenant,
        customer=customer,
        status="processing",
        payment_method="on_account",
        order_date=timezone.now(),
        total=Decimal("10.00"),
        fulfilment_type=fulfilment,
        pickup_date=date(2026, 6, 1) if fulfilment == "pickup" else None,
        delivery_date=date(2026, 6, 1) if fulfilment == "delivery" else None,
        pickup_location=location if fulfilment == "pickup" else None,
    )
    OrderLine.objects.create(
        order=order,
        product=product,
        quantity=2,
        unit_price=Decimal("5.00"),
        total_price=Decimal("10.00"),
        total_tax=Decimal("0.41"),
        tax_rate=Decimal("0.0900"),
    )
    return order


def _make_schedule(
    tenant: Tenant,
    customer: Customer,
    template: Order,
    *,
    next_run: date,
    frequency: str = "weekly",
    is_active: bool = True,
    paused_until: date | None = None,
    skip_template_link: bool = False,
) -> OrderSchedule:
    """Maak een OrderSchedule en koppel meteen een ScheduleTemplate via de
    backfill-helper. Sinds COMMIT_7 leest `generate_due_order` uit
    `schedule.template`, dus tests die de generate-flow valideren hebben een
    gekoppelde ScheduleTemplate nodig. Gebruik `skip_template_link=True` om
    een schedule zonder template aan te maken (bv. voor fail-closed-tests).
    """
    from django.apps import apps as live_apps

    from recurring_orders._backfill_schedule_templates import ensure_template_for_schedule

    schedule = OrderSchedule.objects.create(
        tenant=tenant,
        customer=customer,
        template_order=template,
        frequency=frequency,
        start_date=next_run,
        next_run_date=next_run,
        is_active=is_active,
        paused_until=paused_until,
        created_by_tenant=True,
    )
    if not skip_template_link:
        schedule_template, _ = ensure_template_for_schedule(live_apps, schedule)
        if schedule_template is not None:
            schedule.template = schedule_template
            schedule.save(update_fields=["template", "updated_at"])
    return schedule


class GenerateDueOrderHappyPathTests(MadeFlowTestCase):
    """Service-laag: generate_due_order maakt order, link, update schedule, enqueued mail."""

    def setUp(self) -> None:
        super().setUp()
        self.product = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.location = _make_pickup_location(self.tenant)
        self.template = _make_template_order(
            self.tenant, self.customer, self.product, self.location
        )
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        self.schedule = _make_schedule(
            self.tenant, self.customer, self.template, next_run=timezone.localdate()
        )

    @patch("recurring_orders.services.generate.enqueue")
    def test_creates_order_link_and_updates_schedule(self, mock_enqueue: MagicMock) -> None:
        with self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(self.schedule)
        assert order is not None
        self.assertEqual(order.customer_id, self.customer.id)
        self.assertEqual(order.pickup_date, self.schedule.start_date)
        self.assertTrue(ScheduleOrderLink.objects.filter(order=order).exists())

        self.schedule.refresh_from_db()
        self.assertIsNotNone(self.schedule.last_generated_at)
        # Volgende run = +7 dagen (weekly)
        self.assertEqual(self.schedule.next_run_date, self.schedule.start_date + timedelta(days=7))

    @patch("recurring_orders.services.generate.enqueue")
    def test_enqueue_called_with_queue_route(self, mock_enqueue: MagicMock) -> None:
        with self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(self.schedule)
        assert order is not None
        mock_enqueue.assert_called_once()
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "auto_recurring_order_created")
        self.assertEqual(kwargs["recipient"], self.customer.email)
        self.assertEqual(kwargs["context_ids"]["order_id"], order.id)
        self.assertEqual(kwargs["context_ids"]["schedule_id"], self.schedule.id)
        self.assertIn(str(self.schedule.id), kwargs["idempotency_key"])

    @patch("recurring_orders.services.generate.enqueue")
    def test_existing_link_blocks_new_generation(self, mock_enqueue: MagicMock) -> None:
        """exists()-check op (schedule, run_date) skipt dubbele generatie."""
        # Maak handmatig een link voor de schedule.next_run_date alsof een eerdere run was
        previous_order = _make_template_order(
            self.tenant, self.customer, self.product, self.location
        )
        ScheduleOrderLink.objects.create(
            schedule=self.schedule,
            order=previous_order,
            run_date=self.schedule.next_run_date,
        )
        with self.captureOnCommitCallbacks(execute=True):
            result = generate_due_order(self.schedule)
        self.assertIsNone(result)
        mock_enqueue.assert_not_called()
        # De dag is gedekt: de afspraak schuift door naar de volgende keer in
        # plaats van elk kwartier op deze datum te blijven hangen (21 sep 2026).
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, self.schedule.start_date + timedelta(days=7))

    def test_idempotency_key_is_deterministic(self) -> None:
        """UUID5 helper produceert telkens dezelfde UUID voor zelfde (schedule, run_date)."""
        from recurring_orders.services import _build_idempotency_key

        key1 = _build_idempotency_key(42, date(2026, 5, 12))
        key2 = _build_idempotency_key(42, date(2026, 5, 12))
        key3 = _build_idempotency_key(42, date(2026, 5, 19))
        self.assertEqual(key1, key2)
        self.assertNotEqual(key1, key3)

    @patch("recurring_orders.services.generate.enqueue")
    def test_delivery_template_returns_none(self, mock_enqueue: MagicMock) -> None:
        delivery_template = _make_template_order(
            self.tenant, self.customer, self.product, self.location, fulfilment="delivery"
        )
        schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=delivery_template,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate(),
            created_by_tenant=True,
        )
        with self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(schedule)
        self.assertIsNone(order)
        mock_enqueue.assert_not_called()


class GenerateDueOrderDualRouteTests(MadeFlowTestCase):
    """Dual-route assert: notifications.services en accounts.services worden niet
    parallel aangeroepen voor auto-recurring mail (Beslissing 6 uit plan).
    """

    def setUp(self) -> None:
        super().setUp()
        self.product = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.location = _make_pickup_location(self.tenant)
        self.template = _make_template_order(
            self.tenant, self.customer, self.product, self.location
        )
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        self.schedule = _make_schedule(
            self.tenant, self.customer, self.template, next_run=timezone.localdate()
        )

    @patch("recurring_orders.services.generate.enqueue")
    def test_no_parallel_mail_via_django_backend(self, mock_enqueue: MagicMock) -> None:
        """Dual-route vangnet: geen parallel mail via Django's mail backend
        terwijl wij de queue-route gebruiken. mail.outbox vangt alle mails die
        notifications.services of accounts.services via Django's send_mail of
        EmailMultiAlternatives.send zouden sturen.
        """
        mail.outbox = []
        with self.captureOnCommitCallbacks(execute=True):
            generate_due_order(self.schedule)
        self.assertEqual(len(mail.outbox), 0)
        mock_enqueue.assert_called_once()


class CommandIntegrationTests(MadeFlowTestCase):
    """call_command("generate_recurring_orders") tests met DB-state."""

    def setUp(self) -> None:
        super().setUp()
        self.product = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.location = _make_pickup_location(self.tenant)
        self.template = _make_template_order(
            self.tenant, self.customer, self.product, self.location
        )
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )

    @patch("recurring_orders.services.generate.enqueue")
    def test_due_schedule_processed(self, mock_enqueue: MagicMock) -> None:
        schedule = _make_schedule(
            self.tenant, self.customer, self.template, next_run=timezone.localdate()
        )
        out = StringIO()
        with self.captureOnCommitCallbacks(execute=True):
            call_command("generate_recurring_orders", stdout=out)
        self.assertIn("created=1", out.getvalue())
        self.assertTrue(ScheduleOrderLink.objects.filter(schedule=schedule).exists())

    @patch("recurring_orders.services.generate.enqueue")
    def test_paused_schedule_skipped(self, mock_enqueue: MagicMock) -> None:
        _make_schedule(
            self.tenant,
            self.customer,
            self.template,
            next_run=timezone.localdate(),
            paused_until=timezone.localdate() + timedelta(days=14),
        )
        out = StringIO()
        call_command("generate_recurring_orders", stdout=out)
        self.assertIn("created=0", out.getvalue())
        mock_enqueue.assert_not_called()

    @patch("recurring_orders.services.generate.enqueue")
    def test_paused_schedule_generates_first_order_after_pause(
        self, mock_enqueue: MagicMock
    ) -> None:
        # COMMIT_6: na een pauze schuift next_run_date door tot ná paused_until.
        # paused_until ligt in de toekomst t.o.v. today (de OUDE today-gate zou
        # de schedule skippen), maar <= next_run_date, dus de nieuwe gate laat
        # de eerste afhaal ná de pauze zijn 7 dagen productietijd krijgen.
        today = timezone.localdate()
        self.tenant.recurring_order_advance_days = 7
        self.tenant.save(update_fields=["recurring_order_advance_days"])
        schedule = _make_schedule(
            self.tenant,
            self.customer,
            self.template,
            next_run=today + timedelta(days=7),
            paused_until=today + timedelta(days=3),
        )
        out = StringIO()
        with self.captureOnCommitCallbacks(execute=True):
            call_command("generate_recurring_orders", stdout=out)
        self.assertIn("created=1", out.getvalue())
        self.assertTrue(ScheduleOrderLink.objects.filter(schedule=schedule).exists())

    @patch("recurring_orders.services.generate.enqueue")
    def test_paused_schedule_beyond_threshold_not_yet_due(self, mock_enqueue: MagicMock) -> None:
        # De eerste afhaal ná de pauze ligt nog buiten het lead-venster: nog
        # niks genereren (geen order op de dag zelf, lead-time intact).
        today = timezone.localdate()
        self.tenant.recurring_order_advance_days = 7
        self.tenant.save(update_fields=["recurring_order_advance_days"])
        _make_schedule(
            self.tenant,
            self.customer,
            self.template,
            next_run=today + timedelta(days=20),
            paused_until=today + timedelta(days=3),
        )
        out = StringIO()
        call_command("generate_recurring_orders", stdout=out)
        self.assertIn("created=0", out.getvalue())
        mock_enqueue.assert_not_called()

    @patch("recurring_orders.services.generate.enqueue")
    def test_inactive_schedule_skipped(self, mock_enqueue: MagicMock) -> None:
        _make_schedule(
            self.tenant,
            self.customer,
            self.template,
            next_run=timezone.localdate(),
            is_active=False,
        )
        out = StringIO()
        call_command("generate_recurring_orders", stdout=out)
        self.assertIn("created=0", out.getvalue())
        mock_enqueue.assert_not_called()

    @patch("recurring_orders.services.generate.enqueue")
    def test_future_schedule_not_due_skipped(self, mock_enqueue: MagicMock) -> None:
        # next_run veel later dan today + lead_days
        future = timezone.localdate() + timedelta(days=30)
        _make_schedule(self.tenant, self.customer, self.template, next_run=future)
        out = StringIO()
        call_command("generate_recurring_orders", stdout=out)
        self.assertIn("created=0", out.getvalue())
        mock_enqueue.assert_not_called()

    @patch("recurring_orders.services.generate.enqueue")
    def test_dry_run_creates_nothing(self, mock_enqueue: MagicMock) -> None:
        _make_schedule(self.tenant, self.customer, self.template, next_run=timezone.localdate())
        out = StringIO()
        call_command("generate_recurring_orders", "--dry-run", stdout=out)
        self.assertIn("[DRY-RUN]", out.getvalue())
        self.assertFalse(ScheduleOrderLink.objects.exists())
        mock_enqueue.assert_not_called()


class SmokeRecurringOrdersCommandTests(MadeFlowTestCase):
    """De deploy-smoke oefent de API zonder klantcommunicatie."""

    def setUp(self) -> None:
        super().setUp()
        product = _make_product(self.tenant, self.vat_laag, self.price_category)
        location = _make_pickup_location(self.tenant)
        _make_template_order(self.tenant, self.customer, product, location)

    @patch("notifications.email_queue.enqueue.send_email_task.delay")
    @patch("django.db.transaction.on_commit", side_effect=lambda callback: callback())
    def test_smoke_never_dispatches_email(
        self, mock_on_commit: MagicMock, mock_delay: MagicMock
    ) -> None:
        out = StringIO()

        call_command("smoke_recurring_orders", "--tenant", self.tenant.slug, stdout=out)

        self.assertIn("ALL PASS 6/6", out.getvalue())
        self.assertGreaterEqual(mock_on_commit.call_count, 2)
        mock_delay.assert_not_called()


class CommandTenantIsolationTests(TwoTenantTestCase):
    """Per-tenant iteratie levert geen orders voor andere tenant."""

    def setUp(self) -> None:
        super().setUp()
        self.product_a = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.location_a = _make_pickup_location(self.tenant)
        self.template_a = _make_template_order(
            self.tenant, self.customer, self.product_a, self.location_a
        )
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )

        self.product_b = _make_product(
            self.other_tenant, self.other_vat_laag, self.other_price_category, name="Brood B"
        )
        self.location_b = _make_pickup_location(self.other_tenant)
        self.template_b = _make_template_order(
            self.other_tenant, self.other_customer, self.product_b, self.location_b
        )
        CustomerAccount.objects.create(
            user=self.other_user,
            customer=self.other_customer,
            tenant=self.other_tenant,
            allows_on_account=True,
        )

        today = timezone.localdate()
        self.schedule_a = _make_schedule(
            self.tenant, self.customer, self.template_a, next_run=today
        )
        self.schedule_b = _make_schedule(
            self.other_tenant, self.other_customer, self.template_b, next_run=today
        )

    @patch("recurring_orders.services.generate.enqueue")
    def test_tenant_filter_only_processes_own(self, mock_enqueue: MagicMock) -> None:
        out = StringIO()
        with self.captureOnCommitCallbacks(execute=True):
            call_command("generate_recurring_orders", "--tenant", self.tenant.slug, stdout=out)

        a_links = ScheduleOrderLink.objects.filter(schedule=self.schedule_a).count()
        b_links = ScheduleOrderLink.objects.filter(schedule=self.schedule_b).count()
        self.assertEqual(a_links, 1)
        self.assertEqual(b_links, 0)
