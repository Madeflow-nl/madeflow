"""Een vaste bestelling op een tijdelijke afhaallocatie wordt op elke ingang geweigerd."""

from __future__ import annotations

from datetime import date, timedelta
from io import StringIO
from unittest.mock import MagicMock, patch

from django.core.management import call_command

from accounts.models import CustomerAccount
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import PickupLocation
from recurring_orders.models import ScheduleOrderLink
from recurring_orders.serializers_wijzig import ScheduleWijzigSerializer
from recurring_orders.services import create_schedule
from recurring_orders.services.checkout_intent import (
    CheckoutIntentValidationError,
    save_checkout_intent,
)
from recurring_orders.services.create import ScheduleValidationError
from recurring_orders.services.template_edit import (
    TemporaryLocationError,
    update_template_location,
)
from recurring_orders.services.temporary_location import (
    TEMPORARY_LOCATION_MESSAGE,
    open_recurring_count,
    temporary_location_refusal,
)
from recurring_orders.tests_closure_skip import (
    _make_pickup_location,
    _make_product,
    _make_schedule,
    _make_template_order,
)

CMD_ENQUEUE = "recurring_orders.management.commands.generate_recurring_orders.enqueue"
SVC_ENQUEUE = "recurring_orders.services.generate.enqueue"


class TemporaryLocationRefusalTests(MadeFlowTestCase):
    def test_alleen_tijdelijke_locatie_geeft_weigertekst(self) -> None:
        vast = PickupLocation(tenant=self.tenant, name="Winkel")
        tijdelijk = PickupLocation(tenant=self.tenant, name="Markt", available_until=date.max)
        self.assertIsNone(temporary_location_refusal(None))
        self.assertIsNone(temporary_location_refusal(vast))
        self.assertEqual(temporary_location_refusal(tijdelijk), TEMPORARY_LOCATION_MESSAGE)


class TemporaryLocationRecurringEntryTests(FrozenTimeMixin, MadeFlowTestCase):
    """FIXED_NOW = woensdag 6 mei 2026; bronbestelling op 1 juni 2026."""

    def setUp(self) -> None:
        super().setUp()
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        self.product = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.markt = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Markt",
            available_from=date(2026, 6, 1),
            available_until=date(2026, 6, 1),
        )
        self.template = _make_template_order(self.tenant, self.customer, self.product, self.markt)

    def test_create_schedule_weigert(self) -> None:
        with self.assertRaisesMessage(ScheduleValidationError, TEMPORARY_LOCATION_MESSAGE):
            create_schedule(
                tenant=self.tenant,
                customer=self.customer,
                template_order=self.template,
                frequency="weekly",
                weekday_mask=[],
                interval_days=None,
                start_date=date(2026, 6, 8),
                created_by_tenant=True,
            )

    def test_checkout_intent_weigert(self) -> None:
        with self.assertRaisesMessage(CheckoutIntentValidationError, TEMPORARY_LOCATION_MESSAGE):
            save_checkout_intent(
                tenant=self.tenant,
                source_order=self.template,
                frequency="weekly",
                weekday_mask=[],
                interval_days=None,
                start_date=date(2026, 6, 8),
                actor_user=None,
            )

    def test_template_locatie_wijzigen_weigert_service_en_serializer(self) -> None:
        winkel = _make_pickup_location(self.tenant, name="Winkel")
        vaste_bron = _make_template_order(self.tenant, self.customer, self.product, winkel)
        schedule = _make_schedule(self.tenant, self.customer, vaste_bron, next_run=date(2026, 6, 8))

        with self.assertRaisesMessage(TemporaryLocationError, TEMPORARY_LOCATION_MESSAGE):
            update_template_location(schedule=schedule, new_location=self.markt)

        serializer = ScheduleWijzigSerializer(
            data={"pickup_location_id": self.markt.pk},
            context={"tenant": self.tenant, "schedule": schedule},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn(TEMPORARY_LOCATION_MESSAGE, str(serializer.errors["pickup_location_id"]))


@patch("recurring_orders.services.closure_shift.enqueue", MagicMock())
class CronOutsideLocationPeriodTests(FrozenTimeMixin, MadeFlowTestCase):
    """Vangnet: een afspraak op een locatie waarvan de periode voorbij is maakt geen order."""

    def setUp(self) -> None:
        super().setUp()
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        product = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.location = _make_pickup_location(self.tenant)
        template = _make_template_order(self.tenant, self.customer, product, self.location)
        self.run_day = self.FIXED_NOW.date()
        self.schedule = _make_schedule(self.tenant, self.customer, template, next_run=self.run_day)

    @patch(CMD_ENQUEUE)
    @patch(SVC_ENQUEUE)
    def test_geen_order_buiten_periode(self, _svc: MagicMock, _cmd: MagicMock) -> None:
        self.location.available_until = self.run_day - timedelta(days=1)
        self.location.save(update_fields=["available_until"])
        out = StringIO()

        with self.assertLogs("recurring_orders", level="ERROR") as logs:
            call_command("generate_recurring_orders", stdout=out)

        self.assertFalse(ScheduleOrderLink.objects.filter(schedule=self.schedule).exists())
        self.assertIn("created=0", out.getvalue())
        self.assertTrue(
            any("generate_recurring_orders_outside_location_period" in m for m in logs.output)
        )


class OpenRecurringCountTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        self.product = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.location = _make_pickup_location(self.tenant)

    def test_telt_actieve_en_negeert_gestopte_afspraken(self) -> None:
        self.assertEqual(open_recurring_count(self.location), 0)
        template = _make_template_order(self.tenant, self.customer, self.product, self.location)
        schedule = _make_schedule(self.tenant, self.customer, template, next_run=date(2026, 6, 8))
        self.assertEqual(open_recurring_count(self.location), 1)

        schedule.is_active = False
        schedule.save(update_fields=["is_active"])
        self.assertEqual(open_recurring_count(self.location), 0)
