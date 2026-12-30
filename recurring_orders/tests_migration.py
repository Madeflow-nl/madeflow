"""Data-migratie tests (COMMIT_5): backfill van ScheduleTemplate uit OrderSchedule.

Roept de helper `_backfill_schedule_templates.run` direct aan tegen de live
`apps`-registry. De helper werkt zowel voor de migratie-context (apps via
RunPython) als voor tests (live apps).
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.apps import apps as live_apps
from django.utils import timezone

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from products.models import Product, ProductPrice
from recurring_orders._backfill_schedule_templates import run as backfill_run
from recurring_orders.models import OrderSchedule, ScheduleTemplate, ScheduleTemplateLine


class BackfillScheduleTemplatesTests(MadeFlowTestCase):
    """Helper kopieert OrderSchedule + template_order naar ScheduleTemplate + lines."""

    def setUp(self) -> None:
        super().setUp()
        CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij",
            address="Teststraat 1, 1234 AB Teststad",
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            vat_category=self.vat_laag,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("5.00")
        )

    def _make_pickup_template(
        self,
        *,
        payment_method: str = "on_account",
        notes: str = "",
        options: list[dict[str, str]] | None = None,
    ) -> Order:
        template = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method=payment_method,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 6, 1),
            pickup_location=self.location,
            notes=notes,
        )
        OrderLine.objects.create(
            order=template,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.41"),
            tax_rate=Decimal("0.0900"),
            selected_options=options or [],
        )
        return template

    def _make_schedule(self, template_order: Order) -> OrderSchedule:
        return OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=template_order,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate() + timedelta(days=3),
            created_by_tenant=True,
        )

    def test_data_migration_creates_template_per_schedule(self) -> None:
        template_order = self._make_pickup_template(notes="Graag knapperig")
        schedule = self._make_schedule(template_order)

        counters = backfill_run(live_apps)

        self.assertEqual(counters["templates_created"], 1)
        self.assertEqual(counters["lines_copied"], 1)
        template = ScheduleTemplate.objects.get(legacy_schedule_id=schedule.id)
        self.assertEqual(template.tenant_id, self.tenant.id)
        self.assertEqual(template.customer_id, self.customer.id)
        self.assertEqual(template.pickup_location_id, self.location.id)
        self.assertEqual(template.payment_method, "on_account")
        self.assertEqual(template.notes, "Graag knapperig")
        self.assertEqual(template.lines.count(), 1)

    def test_data_migration_copies_selected_options(self) -> None:
        snapshot = [{"id": "5", "name": "Glutenvrij", "price": "0.50"}]
        template_order = self._make_pickup_template(options=snapshot)
        self._make_schedule(template_order)

        backfill_run(live_apps)

        line = ScheduleTemplateLine.objects.first()
        assert line is not None
        self.assertEqual(line.selected_options, snapshot)

    def test_data_migration_idempotent_on_rerun(self) -> None:
        template_order = self._make_pickup_template()
        self._make_schedule(template_order)

        first = backfill_run(live_apps)
        second = backfill_run(live_apps)

        self.assertEqual(first["templates_created"], 1)
        self.assertEqual(second["templates_created"], 0)
        self.assertEqual(second["skipped_existing"], 1)
        self.assertEqual(ScheduleTemplate.objects.count(), 1)

    def test_data_migration_skips_delivery_without_address(self) -> None:
        # Een bezorging zonder adres op de order en zonder adres op de klantkaart
        # levert geen sjabloon op; dat zou elke run een order zonder adres geven.
        delivery_template = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="delivery",
            delivery_date=date(2026, 6, 1),
        )
        OrderLine.objects.create(
            order=delivery_template,
            product=self.product,
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00"),
            total_tax=Decimal("0.21"),
            tax_rate=Decimal("0.0900"),
        )
        self._make_schedule(delivery_template)

        counters = backfill_run(live_apps)

        self.assertEqual(counters["templates_created"], 0)
        self.assertEqual(counters["skipped_no_delivery_address"], 1)
        self.assertEqual(ScheduleTemplate.objects.count(), 0)

    def test_data_migration_fallback_payment_method(self) -> None:
        """Lege payment_method op template_order valt terug op 'on_account'."""
        template_order = self._make_pickup_template(payment_method="")
        self._make_schedule(template_order)

        backfill_run(live_apps)

        template = ScheduleTemplate.objects.first()
        assert template is not None
        self.assertEqual(template.payment_method, "on_account")
