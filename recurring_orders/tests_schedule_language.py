"""Vaste bestelling bezit haar eigen toekomstige taal (COMMIT_55)."""

from __future__ import annotations

import importlib
from decimal import Decimal

from django.db import IntegrityError, migrations, transaction
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.models.location import PickupLocation
from recurring_orders.models import OrderSchedule, ScheduleTemplate
from recurring_orders.services.create import ScheduleValidationError, update_schedule


class ScheduleLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Bakkerij")
        self.template_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            status="processing",
            total=Decimal("25.00"),
            language="de",
        )

    def schedule(self, **changes: object) -> OrderSchedule:
        today = timezone.localdate()
        values: dict[str, object] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "template_order": self.template_order,
            "frequency": "weekly",
            "start_date": today,
            "next_run_date": today,
            "created_by_tenant": True,
        }
        values.update(changes)
        return OrderSchedule.objects.create(**values)

    def template(self) -> ScheduleTemplate:
        return ScheduleTemplate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            payment_method="on_account",
        )

    def test_existing_schedule_is_dutch_and_migration_only_adds(self) -> None:
        # Ook al is de (deprecated) template_order Duits: die is geen taalbron.
        self.assertEqual(self.schedule().language, "nl")
        module = importlib.import_module("recurring_orders.migrations.0020_schedule_language")
        soorten = {type(op) for op in module.Migration.operations}
        self.assertEqual(soorten, {migrations.AddField, migrations.AddConstraint})

    def test_database_refuses_unsupported_language(self) -> None:
        for taal in ("es", "", "NL"):
            with self.subTest(taal=taal), self.assertRaises(IntegrityError), transaction.atomic():
                self.schedule(language=taal)
        self.assertFalse(OrderSchedule.objects.exists())

    def test_template_switch_never_rewrites_the_language(self) -> None:
        schedule = self.schedule(language="fr", template=self.template())
        schedule.template = self.template()
        schedule.save(update_fields=["template", "updated_at"])
        schedule.refresh_from_db()
        self.assertEqual(schedule.language, "fr")

    def test_generic_update_cannot_change_the_language(self) -> None:
        schedule = self.schedule(language="en")
        with self.assertRaises(ScheduleValidationError):
            update_schedule(schedule, language="de")
        schedule.refresh_from_db()
        self.assertEqual(schedule.language, "en")
