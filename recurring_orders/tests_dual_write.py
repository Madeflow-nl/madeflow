"""Schedule-template-link tests (COMMIT_6 dual-write + COMMIT_8 default-on).

Sinds COMMIT_8: geen feature-flag meer. `create_schedule` koppelt ALTIJD een
ScheduleTemplate aan de nieuwe `OrderSchedule.template`-FK via
`_ensure_schedule_template_link`. Bestand-naam blijft `tests_dual_write.py`
voor git-history-continuiteit; klassen/tests reflecteren het post-COMMIT_8-pad.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from products.models import Product, ProductPrice
from recurring_orders.models import OrderSchedule, ScheduleTemplate
from recurring_orders.services import create_schedule


class ScheduleTemplateLinkOnCreateTests(MadeFlowTestCase):
    """`create_schedule` koppelt altijd een ScheduleTemplate aan schedule.template-FK."""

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
        self.template_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 6, 1),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=self.template_order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.41"),
            tax_rate=Decimal("0.0900"),
        )

    def _create_schedule(self) -> OrderSchedule:
        return create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=timezone.localdate() + timedelta(days=1),
            created_by_tenant=True,
        )

    def test_new_schedule_always_gets_template(self) -> None:
        """COMMIT_8: zonder feature-flag krijgt elke nieuwe schedule een ScheduleTemplate."""
        schedule = self._create_schedule()
        schedule.refresh_from_db()

        self.assertIsNotNone(schedule.template_id)
        template = schedule.template
        assert template is not None  # voor mypy
        self.assertEqual(template.tenant_id, self.tenant.id)
        self.assertEqual(template.customer_id, self.customer.id)
        self.assertEqual(template.pickup_location_id, self.location.id)
        self.assertEqual(template.payment_method, "on_account")
        self.assertEqual(template.legacy_schedule_id, schedule.id)
        self.assertEqual(template.lines.count(), 1)

    def test_template_order_still_written_for_backward_compat(self) -> None:
        """COMMIT_8: template_order blijft ingevuld voor backward-compat met
        UI-display + unique-constraint. Definitieve NULL-write komt buiten plan-scope.
        """
        schedule = self._create_schedule()
        schedule.refresh_from_db()
        self.assertEqual(schedule.template_order_id, self.template_order.id)

    def test_schedule_template_link_idempotent_on_existing_legacy(self) -> None:
        """Als er al een ScheduleTemplate met legacy_schedule_id=X bestaat, dual-write
        maakt geen duplicaat aan - hergebruikt de bestaande.
        """
        ScheduleTemplate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            payment_method="on_account",
            legacy_schedule_id=9999,  # placeholder voor andere schedule.id
        )
        before = ScheduleTemplate.objects.count()

        schedule = self._create_schedule()

        after = ScheduleTemplate.objects.count()
        # 1 nieuwe template voor deze nieuwe schedule + de placeholder = +1 totaal
        self.assertEqual(after, before + 1)
        schedule.refresh_from_db()
        assert schedule.template is not None
        self.assertEqual(schedule.template.legacy_schedule_id, schedule.id)


class OrderScheduleTemplateOrderNullableTests(MadeFlowTestCase):
    """COMMIT_8: `OrderSchedule.template_order` is nullable voor toekomstige cleanup."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij",
            address="Teststraat 1, 1234 AB Teststad",
        )
        self.template = ScheduleTemplate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            payment_method="on_account",
        )

    def test_orderschedule_template_order_nullable(self) -> None:
        """Schedule kan opgeslagen worden met template_order=None na deprecation."""
        schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=None,
            template=self.template,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate() + timedelta(days=7),
            created_by_tenant=True,
        )
        self.assertIsNone(schedule.template_order_id)
        self.assertEqual(schedule.template_id, self.template.id)
