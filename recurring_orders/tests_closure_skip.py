"""Tests voor sluiting-skip in generate_recurring_orders.

Per-schedule: valt `next_run_date` op een gesloten dag (blokkerende mededeling)
voor de pickup-locatie van het schedule, dan deze order overslaan, de afspraak
doorschuiven tot na de sluiting (`shift_past_closure`), en de skips gebundeld in
EEN idempotente mail naar de bakker.

Het doorschuiven zelf is getest in `tests_services_closure_shift.py`; hier gaat
het om de delegatie: roept het commando de service aan, telt het het resultaat,
en blijft een tweede beurt stil.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.utils import timezone

from accounts.models import CustomerAccount
from announcements.models import Announcement
from core.models import Tenant
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from products.models import PriceCategory, Product, ProductPrice, VatCategory
from recurring_orders.models import OrderSchedule, ScheduleOrderLink

CMD_ENQUEUE = "recurring_orders.management.commands.generate_recurring_orders.enqueue"
SVC_ENQUEUE = "recurring_orders.services.generate.enqueue"
# Derde mail-uitgang: de klantmail bij een verschuiving (zie
# tests_services_closure_shift.py voor de inhoudelijke tests).
SHIFT_ENQUEUE = "recurring_orders.services.closure_shift.enqueue"


def _make_product(tenant: Tenant, vat_cat: VatCategory, price_cat: PriceCategory) -> Product:
    product = Product.objects.create(
        tenant=tenant, name="Brood", vat_category=vat_cat, is_active=True
    )
    ProductPrice.objects.create(product=product, category=price_cat, price=Decimal("5.00"))
    return product


def _make_pickup_location(tenant: Tenant, name: str = "Bakkerij") -> PickupLocation:
    return PickupLocation.objects.create(
        tenant=tenant, name=name, address="Teststraat 1, 1234 AB Teststad"
    )


def _make_template_order(
    tenant: Tenant, customer: Customer, product: Product, location: PickupLocation
) -> Order:
    order = Order.objects.create(
        tenant=tenant,
        customer=customer,
        status="processing",
        payment_method="on_account",
        order_date=timezone.now(),
        total=Decimal("10.00"),
        fulfilment_type="pickup",
        pickup_date=date(2026, 6, 1),
        pickup_location=location,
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


def _make_shipping_product(
    tenant: Tenant, vat_cat: VatCategory, price_cat: PriceCategory
) -> Product:
    """Zonder actief verzendkostenproduct weigert het sjabloon elke bezorging."""
    product = Product.objects.create(
        tenant=tenant,
        name="Bezorgkosten",
        vat_category=vat_cat,
        is_active=True,
        is_shipping_fee=True,
    )
    ProductPrice.objects.create(product=product, category=price_cat, price=Decimal("2.50"))
    return product


def _make_delivery_template_order(tenant: Tenant, customer: Customer, product: Product) -> Order:
    """Bronbestelling voor een bezorgafspraak, met een eigen adres erop."""
    order = Order.objects.create(
        tenant=tenant,
        customer=customer,
        status="processing",
        payment_method="on_account",
        order_date=timezone.now(),
        total=Decimal("10.00"),
        fulfilment_type="delivery",
        delivery_date=date(2026, 6, 1),
        shipping_name="Restaurant De Lepel",
        shipping_address_1="Keukenstraat 4",
        shipping_postcode="1234 AB",
        shipping_city="Teststad",
        shipping_country="NL",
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
) -> OrderSchedule:
    """Maak schedule + koppel ScheduleTemplate (vereist door generate_due_order)."""
    from django.apps import apps as live_apps

    from recurring_orders._backfill_schedule_templates import ensure_template_for_schedule

    schedule = OrderSchedule.objects.create(
        tenant=tenant,
        customer=customer,
        template_order=template,
        frequency="weekly",
        start_date=next_run,
        next_run_date=next_run,
        created_by_tenant=True,
    )
    schedule_template, _ = ensure_template_for_schedule(live_apps, schedule)
    if schedule_template is not None:
        schedule.template = schedule_template
        schedule.save(update_fields=["template", "updated_at"])
    return schedule


def _make_closure(
    tenant: Tenant,
    *,
    day: date,
    locations: list[PickupLocation] | None = None,
    body: str = "Wij zijn gesloten.",
) -> Announcement:
    closure = Announcement.objects.create(
        tenant=tenant,
        title="Sluiting",
        body=body,
        start_date=day,
        end_date=day,
        blocks_orders=True,
    )
    if locations:
        closure.pickup_locations.add(*locations)
    return closure


@patch(SHIFT_ENQUEUE, MagicMock())
class CommandClosureSkipTests(MadeFlowTestCase):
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
        self.run_day = timezone.localdate()
        self.schedule = _make_schedule(
            self.tenant, self.customer, self.template, next_run=self.run_day
        )
        self.tenant.notification_email = "bakker@example.com"
        self.tenant.save(update_fields=["notification_email"])

    def _run(self, *args: str) -> str:
        out = StringIO()
        with self.captureOnCommitCallbacks(execute=True):
            call_command("generate_recurring_orders", *args, stdout=out)
        return out.getvalue()

    @patch(CMD_ENQUEUE)
    @patch(SVC_ENQUEUE)
    def test_closed_day_skips_and_shifts_next_run_date(
        self, mock_service_enqueue: MagicMock, mock_command_enqueue: MagicMock
    ) -> None:
        _make_closure(self.tenant, day=self.run_day)  # tenant-breed

        output = self._run()

        self.assertIn("closure_skipped=1", output)
        self.assertIn("closure_shifted=1", output)
        self.assertFalse(ScheduleOrderLink.objects.exists())
        self.schedule.refresh_from_db()
        # Wekelijks: doorgeschoven naar de eerste afhaal na de gesloten dag.
        self.assertEqual(self.schedule.next_run_date, self.run_day + timedelta(days=7))
        mock_service_enqueue.assert_not_called()
        mock_command_enqueue.assert_called_once()
        kwargs = mock_command_enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "tenant_vacation_skip_notice")
        self.assertEqual(kwargs["recipient"], "bakker@example.com")
        self.assertIn("closure-skip", kwargs["idempotency_key"])
        skips = kwargs["context_ids"]["skips"]
        self.assertEqual(len(skips), 1)
        self.assertEqual(skips[0]["schedule_id"], self.schedule.id)
        self.assertEqual(skips[0]["date"], self.run_day.isoformat())
        self.assertEqual(skips[0]["new_date"], (self.run_day + timedelta(days=7)).isoformat())

    @patch(CMD_ENQUEUE)
    @patch(SVC_ENQUEUE)
    def test_open_day_generates_normally(
        self, mock_service_enqueue: MagicMock, mock_command_enqueue: MagicMock
    ) -> None:
        # Geen sluiting op run_day.
        output = self._run()

        self.assertIn("created=1", output)
        self.assertTrue(ScheduleOrderLink.objects.exists())
        mock_command_enqueue.assert_not_called()

    @patch(CMD_ENQUEUE)
    @patch(SVC_ENQUEUE)
    def test_second_run_shifts_nothing_and_generates_the_order(
        self, mock_service_enqueue: MagicMock, mock_command_enqueue: MagicMock
    ) -> None:
        _make_closure(self.tenant, day=self.run_day)

        self._run()
        self.assertFalse(ScheduleOrderLink.objects.exists())  # overgeslagen

        output = self._run()

        # De doorgeschoven datum is open en valt binnen het lead-time-venster,
        # dus de tweede beurt verschuift niets meer maar maakt de order: dit is
        # precies de deadlock die eerst nooit meer doorbroken werd.
        self.assertIn("closure_skipped=0", output)
        self.assertIn("closure_shifted=0", output)
        self.assertIn("created=1", output)
        self.assertTrue(ScheduleOrderLink.objects.filter(schedule=self.schedule).exists())

    @patch(CMD_ENQUEUE)
    @patch(SVC_ENQUEUE)
    def test_location_a_closed_does_not_affect_location_b(
        self, mock_service_enqueue: MagicMock, mock_command_enqueue: MagicMock
    ) -> None:
        location_b = _make_pickup_location(self.tenant, name="Markt B")
        template_b = _make_template_order(self.tenant, self.customer, self.product, location_b)
        schedule_b = _make_schedule(self.tenant, self.customer, template_b, next_run=self.run_day)
        # Sluiting alleen voor locatie A (self.location).
        _make_closure(self.tenant, day=self.run_day, locations=[self.location])

        self._run()

        self.assertFalse(
            ScheduleOrderLink.objects.filter(schedule=self.schedule).exists()
        )  # A overgeslagen
        self.assertTrue(ScheduleOrderLink.objects.filter(schedule=schedule_b).exists())  # B normaal

    @patch(CMD_ENQUEUE)
    @patch(SVC_ENQUEUE)
    def test_repeated_runs_send_a_single_mail(
        self, mock_service_enqueue: MagicMock, mock_command_enqueue: MagicMock
    ) -> None:
        _make_closure(self.tenant, day=self.run_day)

        self._run()
        self._run()
        self._run()

        # De cron draait elk kwartier en raakt echte mensen: nooit een mail-kraan.
        mock_command_enqueue.assert_called_once()

    @patch(CMD_ENQUEUE)
    @patch(SVC_ENQUEUE)
    def test_idempotency_key_follows_the_new_date(
        self, mock_service_enqueue: MagicMock, mock_command_enqueue: MagicMock
    ) -> None:
        _make_closure(self.tenant, day=self.run_day)

        self._run()

        key = mock_command_enqueue.call_args.kwargs["idempotency_key"]
        # Aan de NIEUWE datum, niet de oude: een volgende sluiting geeft daardoor
        # een verse melding in plaats van stilte.
        self.assertIn((self.run_day + timedelta(days=7)).isoformat(), key)
        self.assertNotIn(self.run_day.isoformat(), key)

    @patch(CMD_ENQUEUE)
    @patch(SVC_ENQUEUE)
    def test_bundled_mail_lists_all_skipped_schedules(
        self, mock_service_enqueue: MagicMock, mock_command_enqueue: MagicMock
    ) -> None:
        template_2 = _make_template_order(self.tenant, self.customer, self.product, self.location)
        schedule_2 = _make_schedule(self.tenant, self.customer, template_2, next_run=self.run_day)
        _make_closure(self.tenant, day=self.run_day)  # tenant-breed -> beide dicht

        self._run()

        mock_command_enqueue.assert_called_once()
        skips = mock_command_enqueue.call_args.kwargs["context_ids"]["skips"]
        skipped_ids = {s["schedule_id"] for s in skips}
        self.assertEqual(skipped_ids, {self.schedule.id, schedule_2.id})

    @patch(CMD_ENQUEUE)
    def test_dry_run_sends_no_mail_and_shifts_nothing(
        self, mock_command_enqueue: MagicMock
    ) -> None:
        _make_closure(self.tenant, day=self.run_day)

        output = self._run("--dry-run")

        mock_command_enqueue.assert_not_called()
        self.assertIn("closure_shifted=0", output)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, self.run_day)

    @patch(CMD_ENQUEUE)
    @patch(SVC_ENQUEUE)
    def test_a_failing_shift_does_not_take_down_the_other_schedules(
        self, mock_service_enqueue: MagicMock, mock_command_enqueue: MagicMock
    ) -> None:
        """Een klappende sluiting-tak mag de tenant-lus niet meeslepen.

        Deze tak telde vroeger alleen; sinds het doorschuiven doet hij een
        schrijf-actie, een audit-write en een mail-dispatch. Alle drie kunnen
        gooien (broker weg, DB-hik), en dan zouden zonder vangnet ook alle
        volgende schedules EN alle volgende tenants overgeslagen worden.
        """
        second = _make_schedule(
            self.tenant,
            self.customer,
            _make_template_order(self.tenant, self.customer, self.product, self.location),
            next_run=self.run_day,
        )
        _make_closure(self.tenant, day=self.run_day)  # tenant-breed: beide dicht
        target = "recurring_orders.management.commands.generate_recurring_orders.shift_past_closure"

        with patch(target, side_effect=[RuntimeError("broker weg"), self.run_day]):
            output = self._run()

        self.assertIn("errors=1", output)
        self.assertIn("closure_skipped=2", output)
        self.assertIn("closure_shifted=1", output)  # de tweede is gewoon verwerkt
        # En de bakker krijgt nog steeds zijn melding over beide.
        mock_command_enqueue.assert_called_once()
        skipped_ids = {
            s["schedule_id"] for s in mock_command_enqueue.call_args.kwargs["context_ids"]["skips"]
        }
        self.assertEqual(skipped_ids, {self.schedule.id, second.id})

    @patch(CMD_ENQUEUE)
    @patch(SVC_ENQUEUE)
    def test_no_notification_email_sends_no_mail(
        self, mock_service_enqueue: MagicMock, mock_command_enqueue: MagicMock
    ) -> None:
        self.tenant.notification_email = ""
        self.tenant.save(update_fields=["notification_email"])
        _make_closure(self.tenant, day=self.run_day)

        self._run()

        mock_command_enqueue.assert_not_called()

    def _overslaan(self, dag: date) -> None:
        from core.models.audit_log import ActorType
        from recurring_orders.models import SOORT_OVERSLAAN, ScheduleRunException

        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=dag,
            soort=SOORT_OVERSLAAN,
            regels=[],
            created_by_actor=ActorType.CUSTOMER,
        )

    @patch(CMD_ENQUEUE)
    @patch(SVC_ENQUEUE)
    def test_sluiting_op_een_overgeslagen_dag_is_geen_verschuiving(
        self, mock_service_enqueue: MagicMock, mock_command_enqueue: MagicMock
    ) -> None:
        """Koude blik Fase B, bevinding 3: de klant sloeg de dag zelf al over."""
        from recurring_orders.models import ScheduleRunException

        _make_closure(self.tenant, day=self.run_day)
        self._overslaan(self.run_day)

        with patch(SHIFT_ENQUEUE) as klantmail:
            output = self._run()

        self.assertIn("closure_skipped=0", output)
        klantmail.assert_not_called()
        mock_command_enqueue.assert_not_called()
        self.assertFalse(ScheduleOrderLink.objects.exists())
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, self.run_day + timedelta(days=7))
        uitzondering = ScheduleRunException.objects.get(schedule=self.schedule)
        self.assertIsNotNone(uitzondering.afgehandeld_op)

    @patch(CMD_ENQUEUE)
    @patch(SVC_ENQUEUE)
    def test_doorschuiven_landt_niet_op_een_overgeslagen_dag(
        self, mock_service_enqueue: MagicMock, mock_command_enqueue: MagicMock
    ) -> None:
        _make_closure(self.tenant, day=self.run_day)
        self._overslaan(self.run_day + timedelta(days=7))

        with patch(SHIFT_ENQUEUE) as klantmail:
            self._run()
        # Ronde 2, bevinding 4: de overgeslagen dag is uitgevoerd, niet "vervallen".
        self.assertEqual(klantmail.call_count, 1)
        self.assertFalse(klantmail.call_args.kwargs["context_ids"].get("vervallen"))

        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, self.run_day + timedelta(days=14))


class ClosureSkipMailRenderTests(MadeFlowTestCase):
    """De renderer bouwt een gebundelde mail met klant + datum + reden per skip."""

    def test_renderer_lists_skipped_orders(self) -> None:
        from notifications.email_queue._renderers import render_tenant_vacation_skip_notice

        product = _make_product(self.tenant, self.vat_laag, self.price_category)
        location = _make_pickup_location(self.tenant)
        template = _make_template_order(self.tenant, self.customer, product, location)
        schedule = _make_schedule(
            self.tenant, self.customer, template, next_run=timezone.localdate()
        )
        context_ids = {
            "skips": [
                {
                    "schedule_id": schedule.id,
                    "date": "2026-06-12",
                    "reason": "1e kerstdag gesloten",
                    "new_date": "2026-06-19",
                }
            ]
        }

        subject, html_body, _plain, _from = render_tenant_vacation_skip_notice(
            self.tenant.id, context_ids
        )

        self.assertIn("sluiting", subject.lower())
        self.assertIn(self.customer.name, html_body)
        # Leesbare NL-datums, niet de ruwe ISO-strings uit de task-args.
        self.assertIn("12 juni 2026", html_body)
        self.assertIn("19 juni 2026", html_body)
        self.assertNotIn("2026-06-12", html_body)
        self.assertIn("1e kerstdag gesloten", html_body)

    def test_renderer_flags_a_skip_that_could_not_be_moved(self) -> None:
        from notifications.email_queue._renderers import render_tenant_vacation_skip_notice

        product = _make_product(self.tenant, self.vat_laag, self.price_category)
        location = _make_pickup_location(self.tenant)
        template = _make_template_order(self.tenant, self.customer, product, location)
        schedule = _make_schedule(
            self.tenant, self.customer, template, next_run=timezone.localdate()
        )
        context_ids = {
            "skips": [
                {
                    "schedule_id": schedule.id,
                    "date": "2026-06-12",
                    "reason": "Zomersluiting",
                    "new_date": None,
                }
            ]
        }

        _subject, html_body, _plain, _from = render_tenant_vacation_skip_notice(
            self.tenant.id, context_ids
        )

        # Een vastzitter moet zichtbaar blijven, niet stil wegvallen.
        self.assertIn("nog niet verzet", html_body)
        self.assertIn("12 juni 2026", html_body)

    def test_an_unparseable_date_stays_visible_instead_of_vanishing(self) -> None:
        """Een rommelige datum mag niet stil uit de mail verdwijnen.

        Het `date`-filter geeft op elke string een LEGE string terug, dus de
        conversie hoort in de renderer. Zou hij terugvallen op het template, dan
        leest de bakker "wordt " met een gat, of "12 juni 2026 wordt " zonder
        nieuwe datum, precies in de melding die een vastzitter zichtbaar maakt.
        """
        from notifications.email_queue._renderers import render_tenant_vacation_skip_notice

        product = _make_product(self.tenant, self.vat_laag, self.price_category)
        location = _make_pickup_location(self.tenant)
        template = _make_template_order(self.tenant, self.customer, product, location)
        schedule = _make_schedule(
            self.tenant, self.customer, template, next_run=timezone.localdate()
        )

        _subject, html_body, _plain, _from = render_tenant_vacation_skip_notice(
            self.tenant.id,
            {
                "skips": [
                    {
                        "schedule_id": schedule.id,
                        "date": "geen-datum",
                        "reason": "Zomersluiting",
                        "new_date": None,
                    }
                ]
            },
        )

        self.assertIn(self.customer.name, html_body)
        # De ruwe waarde blijft leesbaar staan; niets verdwijnt stil.
        self.assertIn("geen-datum", html_body)
        self.assertIn("nog niet verzet", html_body)


@patch(SHIFT_ENQUEUE, MagicMock())
class CommandClosureSkipBezorgingTests(MadeFlowTestCase):
    """De cron weegt een bezorgafspraak tegen de tenantbrede sluitingen.

    Een bezorgafspraak heeft geen afhaalpunt. In het commando betekent dat
    `location=None`, en dat is voor `blocked_dates_for` precies "alleen
    tenantbrede sluitingen tellen".
    """

    def setUp(self) -> None:
        super().setUp()
        self.product = _make_product(self.tenant, self.vat_laag, self.price_category)
        _make_shipping_product(self.tenant, self.vat_laag, self.price_category)
        self.location = _make_pickup_location(self.tenant)
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        self.run_day = timezone.localdate()
        self.schedule = _make_schedule(
            self.tenant,
            self.customer,
            _make_delivery_template_order(self.tenant, self.customer, self.product),
            next_run=self.run_day,
        )
        self.tenant.notification_email = "bakker@example.com"
        self.tenant.save(update_fields=["notification_email"])

    def _run(self, *args: str) -> str:
        out = StringIO()
        with self.captureOnCommitCallbacks(execute=True):
            call_command("generate_recurring_orders", *args, stdout=out)
        return out.getvalue()

    @patch(CMD_ENQUEUE)
    @patch(SVC_ENQUEUE)
    def test_tenantbrede_sluiting_slaat_de_bezorging_over_en_schuift_door(
        self, mock_service_enqueue: MagicMock, mock_command_enqueue: MagicMock
    ) -> None:
        _make_closure(self.tenant, day=self.run_day)

        output = self._run()

        self.assertIn("closure_skipped=1", output)
        self.assertIn("closure_shifted=1", output)
        self.assertFalse(ScheduleOrderLink.objects.exists())
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, self.run_day + timedelta(days=7))

    @patch(CMD_ENQUEUE)
    @patch(SVC_ENQUEUE)
    def test_sluiting_van_een_afhaalpunt_raakt_de_bezorging_niet(
        self, mock_service_enqueue: MagicMock, mock_command_enqueue: MagicMock
    ) -> None:
        _make_closure(self.tenant, day=self.run_day, locations=[self.location])

        self._run()

        link = ScheduleOrderLink.objects.get(schedule=self.schedule)
        self.assertEqual(link.order.fulfilment_type, "delivery")
        self.assertEqual(link.order.delivery_date, self.run_day)
