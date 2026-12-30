"""Het herhalingen-overzicht en de ingepland-mail tonen wat er eenmalig meegaat."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from accounts.models import CustomerAccount
from core.models.audit_log import ActorType
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from products.models import Product, ProductPrice
from recurring_orders.models import ScheduleExtraLine
from recurring_orders.services import generate_due_order
from recurring_orders.tests_closure_skip import (
    SVC_ENQUEUE,
    _make_pickup_location,
    _make_product,
    _make_schedule,
    _make_template_order,
)

OVERZICHT = "/herhalingen/"
TODAY = date(2026, 5, 6)


class RecurringOverviewExtraTests(TwoTenantTestCase):
    """De bakker ziet klaargezette extra's vóór de run, alleen van zijn eigen tenant."""

    def setUp(self) -> None:
        super().setUp()
        self.product = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.location = _make_pickup_location(self.tenant)
        template_order = _make_template_order(
            self.tenant, self.customer, self.product, self.location
        )
        self.schedule = _make_schedule(
            self.tenant, self.customer, template_order, next_run=TODAY + timedelta(days=2)
        )
        self.rozijnenbrood = Product.objects.create(
            tenant=self.tenant, name="Rozijnenbrood", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.rozijnenbrood, category=self.price_category, price=Decimal("3.00")
        )

    def _html(self) -> str:
        response = self.client.get(OVERZICHT)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_open_extra_staat_bij_de_afspraak(self) -> None:
        ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=self.rozijnenbrood,
            quantity=1,
            created_by_actor=ActorType.CUSTOMER,
        )

        html = self._html()

        self.assertIn("+ eenmalig:", html)
        self.assertIn("1x Rozijnenbrood", html)

    def test_zonder_extra_geen_regel(self) -> None:
        self.assertNotIn("+ eenmalig:", self._html())

    def test_extra_van_andere_tenant_komt_er_niet_in(self) -> None:
        ander_product = Product.objects.create(
            tenant=self.other_tenant,
            name="Vreemdbrood",
            vat_category=self.other_vat_laag,
            is_active=True,
        )
        ander_location = _make_pickup_location(self.other_tenant)
        ander_template = _make_template_order(
            self.other_tenant, self.other_customer, ander_product, ander_location
        )
        ander_schedule = _make_schedule(
            self.other_tenant,
            self.other_customer,
            ander_template,
            next_run=TODAY + timedelta(days=2),
        )
        ScheduleExtraLine.objects.create(
            tenant=self.other_tenant,
            schedule=ander_schedule,
            product=ander_product,
            quantity=4,
            created_by_actor=ActorType.CUSTOMER,
        )

        html = self._html()

        self.assertNotIn("Vreemdbrood", html)
        self.assertNotIn("+ eenmalig:", html)


@patch(SVC_ENQUEUE, MagicMock())
class IngeplandMailEenmaligTests(FrozenTimeMixin, MadeFlowTestCase):
    """De mail "ingepland" zegt welke regel er maar één keer bij zit."""

    def setUp(self) -> None:
        super().setUp()
        self.product = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.location = _make_pickup_location(self.tenant)
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        template_order = _make_template_order(
            self.tenant, self.customer, self.product, self.location
        )
        self.schedule = _make_schedule(
            self.tenant, self.customer, template_order, next_run=TODAY + timedelta(days=2)
        )
        self.rozijnenbrood = Product.objects.create(
            tenant=self.tenant, name="Rozijnenbrood", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.rozijnenbrood, category=self.price_category, price=Decimal("3.00")
        )

    def test_regel_uit_een_extra_krijgt_het_woord_eenmalig(self) -> None:
        from notifications.email_queue._renderers import render_auto_recurring_order_created

        ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=self.rozijnenbrood,
            quantity=1,
            created_by_actor=ActorType.CUSTOMER,
        )
        order = generate_due_order(self.schedule)
        assert order is not None

        _subject, html, _plain, _from = render_auto_recurring_order_created(
            self.tenant.id, {"order_id": order.id, "schedule_id": self.schedule.id}
        )

        self.assertIn("Rozijnenbrood", html)
        self.assertIn("(eenmalig)", html)

    def test_zonder_extra_staat_het_woord_er_niet(self) -> None:
        from notifications.email_queue._renderers import render_auto_recurring_order_created

        order = generate_due_order(self.schedule)
        assert order is not None

        _subject, html, _plain, _from = render_auto_recurring_order_created(
            self.tenant.id, {"order_id": order.id, "schedule_id": self.schedule.id}
        )

        self.assertNotIn("(eenmalig)", html)
