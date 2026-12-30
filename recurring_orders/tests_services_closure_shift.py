"""Tests voor `shift_past_closure`: doorschuiven in plaats van eeuwig overslaan.

Een afspraak die tijdens een sluiting zijn afhaaldag raakt bleef daar staan en
genereerde nooit meer een order (deadlock, niet vertraging). Deze tests borgen
dat hij doorschuift naar de eerste afhaal ná de sluiting, dat aansluitende
sluitingen in één sprong worden overbrugd, en dat een onmogelijke configuratie
fail-closed eindigt in plaats van in een stille vastloper.

Klok bevroren via `FrozenTimeMixin` (woensdag 6 mei 2026); geen enkele datum
hieronder komt uit de live klok.
"""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import MagicMock, patch

from announcements.models import Announcement
from core.models import Tenant
from core.models.audit_log import ActorType, AuditLog
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from orders.models import PickupLocation
from recurring_orders.models import FREQUENCY_CUSTOM_INTERVAL, OrderSchedule
from recurring_orders.services.closure_shift import MAX_CLOSURE_HOPS, shift_past_closure
from recurring_orders.tests_closure_skip import (
    _make_delivery_template_order,
    _make_pickup_location,
    _make_product,
    _make_schedule,
    _make_shipping_product,
    _make_template_order,
)

# De bevroren "vandaag" en een woensdag een week later.
TODAY = date(2026, 5, 6)
RUN_DAY = date(2026, 5, 13)

SHIFT_ENQUEUE = "recurring_orders.services.closure_shift.enqueue"


def _closure(
    tenant: Tenant,
    *,
    start: date,
    end: date,
    locations: list[PickupLocation] | None = None,
    body: str = "Wij zijn dicht.",
    visible: bool = False,
) -> Announcement:
    closure = Announcement.objects.create(
        tenant=tenant,
        title="Sluiting",
        body=body,
        start_date=start,
        end_date=end,
        blocks_orders=True,
        show_on_website=visible,
    )
    if locations:
        closure.pickup_locations.add(*locations)
    return closure


@patch(SHIFT_ENQUEUE, MagicMock())
class ShiftPastClosureTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        product = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.location = _make_pickup_location(self.tenant)
        template_order = _make_template_order(self.tenant, self.customer, product, self.location)
        self.schedule = _make_schedule(self.tenant, self.customer, template_order, next_run=RUN_DAY)

    def test_schedule_inside_three_week_closure_lands_on_first_pickup_after(self) -> None:
        _closure(self.tenant, start=date(2026, 5, 10), end=date(2026, 5, 31))

        new_date = shift_past_closure(self.schedule)

        # Wekelijks vanaf 13 mei: 20 mei en 27 mei vallen nog in de sluiting.
        self.assertEqual(new_date, date(2026, 6, 3))
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, date(2026, 6, 3))

    def test_two_adjacent_closures_are_bridged_in_one_call(self) -> None:
        _closure(self.tenant, start=date(2026, 5, 10), end=date(2026, 5, 16))
        _closure(self.tenant, start=date(2026, 5, 17), end=date(2026, 5, 23))

        new_date = shift_past_closure(self.schedule)

        # Sprong 1 landt op 20 mei (nog dicht), sprong 2 op 27 mei (open).
        self.assertEqual(new_date, date(2026, 5, 27))

    def test_overlapping_closures_cost_a_single_hop(self) -> None:
        _closure(self.tenant, start=date(2026, 5, 10), end=date(2026, 5, 20))
        _closure(self.tenant, start=date(2026, 5, 15), end=date(2026, 5, 31))

        self.assertEqual(shift_past_closure(self.schedule), date(2026, 6, 3))

    def test_open_day_is_left_untouched(self) -> None:
        self.assertIsNone(shift_past_closure(self.schedule))

        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, RUN_DAY)
        self.assertFalse(AuditLog.objects.filter(action="next_run_date_changed").exists())

    def test_shift_is_written_to_the_audit_log(self) -> None:
        _closure(self.tenant, start=date(2026, 5, 10), end=date(2026, 5, 31))

        shift_past_closure(self.schedule)

        entry = AuditLog.objects.get(action="next_run_date_changed")
        self.assertEqual(entry.actor_type, ActorType.SYSTEM)
        self.assertEqual(entry.field_changes["next_run_date"]["old"], RUN_DAY.isoformat())
        self.assertEqual(entry.field_changes["next_run_date"]["new"], "2026-06-03")

    def test_closure_for_another_location_does_not_move_this_schedule(self) -> None:
        other_location = _make_pickup_location(self.tenant, name="Markt B")
        _closure(
            self.tenant,
            start=date(2026, 5, 10),
            end=date(2026, 5, 31),
            locations=[other_location],
        )

        self.assertIsNone(shift_past_closure(self.schedule))

    def test_impossible_config_fails_closed_instead_of_hanging(self) -> None:
        # Dagelijks interval met een sluiting langer dan de iteratie-cap (366)
        # van `first_run_after`: die gooit, en wij vangen dat als eigen alarm.
        self.schedule.frequency = FREQUENCY_CUSTOM_INTERVAL
        self.schedule.interval_days = 1
        self.schedule.save(update_fields=["frequency", "interval_days", "updated_at"])
        _closure(self.tenant, start=date(2026, 5, 10), end=date(2026, 5, 10) + timedelta(days=400))

        with self.assertLogs("recurring_orders.services.closure_shift", level="ERROR"):
            self.assertIsNone(shift_past_closure(self.schedule))

        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, RUN_DAY)

    def test_hop_limit_fails_closed_instead_of_looping_forever(self) -> None:
        # Losse sluitingen op elke afhaaldag: elke sprong kost een eigen hop.
        for week in range(MAX_CLOSURE_HOPS + 1):
            day = RUN_DAY + timedelta(days=7 * week)
            _closure(self.tenant, start=day, end=day)

        with self.assertLogs("recurring_orders.services.closure_shift", level="ERROR"):
            self.assertIsNone(shift_past_closure(self.schedule))

        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, RUN_DAY)

    def test_schedule_without_template_is_skipped_with_a_log_line(self) -> None:
        _closure(self.tenant, start=date(2026, 5, 10), end=date(2026, 5, 31))
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(template=None)
        self.schedule.refresh_from_db()

        with self.assertLogs("recurring_orders.services.closure_shift", level="WARNING"):
            self.assertIsNone(shift_past_closure(self.schedule))

        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, RUN_DAY)


@patch(SHIFT_ENQUEUE, MagicMock())
class ShiftPastClosureTenantIsolationTests(FrozenTimeMixin, TwoTenantTestCase):
    def test_closure_of_another_tenant_never_moves_this_schedule(self) -> None:
        product = _make_product(self.tenant, self.vat_laag, self.price_category)
        location = _make_pickup_location(self.tenant)
        template_order = _make_template_order(self.tenant, self.customer, product, location)
        schedule = _make_schedule(self.tenant, self.customer, template_order, next_run=RUN_DAY)
        _closure(self.other_tenant, start=date(2026, 5, 10), end=date(2026, 5, 31))

        self.assertIsNone(shift_past_closure(schedule))

        schedule.refresh_from_db()
        self.assertEqual(schedule.next_run_date, RUN_DAY)


@patch(SHIFT_ENQUEUE, MagicMock())
class ShiftPastClosureNeverLandsInThePastTests(FrozenTimeMixin, MadeFlowTestCase):
    """Een vastzitter mag nooit doorschuiven naar een datum die zelf al voorbij is.

    De cron haalt schedules op met alleen een bovengrens, dus een afspraak die
    maanden geleden op een gesloten dag vast kwam te staan komt hier binnen met
    een datum ver in het verleden. Schoof die door tot enkel voorbij de OUDE
    sluiting, dan kreeg de klant een mail met een afhaaldag die al geweest was.
    """

    def setUp(self) -> None:
        super().setUp()
        product = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.location = _make_pickup_location(self.tenant)
        self.template_order = _make_template_order(
            self.tenant, self.customer, product, self.location
        )

    def _schedule_at(self, run_date: date) -> OrderSchedule:
        return _make_schedule(self.tenant, self.customer, self.template_order, next_run=run_date)

    def test_old_closure_does_not_shift_to_another_past_date(self) -> None:
        # Vast sinds de kerstsluiting van 2025; vandaag is 6 mei 2026.
        schedule = self._schedule_at(date(2025, 12, 25))
        _closure(self.tenant, start=date(2025, 12, 24), end=date(2025, 12, 26))

        new_date = shift_past_closure(schedule)

        self.assertIsNotNone(new_date)
        self.assertGreaterEqual(new_date, TODAY)  # type: ignore[arg-type]
        schedule.refresh_from_db()
        self.assertGreaterEqual(schedule.next_run_date, TODAY)

    def test_customer_is_never_mailed_a_date_that_already_passed(self) -> None:
        schedule = self._schedule_at(date(2025, 12, 25))
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        _closure(self.tenant, start=date(2025, 12, 24), end=date(2025, 12, 26))

        with patch(SHIFT_ENQUEUE) as mock_enqueue:
            shift_past_closure(schedule)

        mailed = date.fromisoformat(mock_enqueue.call_args.kwargs["context_ids"]["new_date"])
        self.assertGreaterEqual(mailed, TODAY)

    def test_current_closure_still_shifts_to_just_after_it(self) -> None:
        # De grens mag de normale sprong niet verder duwen dan nodig.
        schedule = self._schedule_at(RUN_DAY)
        _closure(self.tenant, start=date(2026, 5, 10), end=date(2026, 5, 31))

        self.assertEqual(shift_past_closure(schedule), date(2026, 6, 3))


class ClosureShiftCustomerMailTests(FrozenTimeMixin, MadeFlowTestCase):
    """De klant hoort EEN keer dat zijn vaste bestelling opschuift.

    De cron draait elk kwartier en raakt echte mensen: de idempotency-key is het
    enige wat tussen de klant en een mail-kraan staat.
    """

    def setUp(self) -> None:
        super().setUp()
        product = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.location = _make_pickup_location(self.tenant)
        template_order = _make_template_order(self.tenant, self.customer, product, self.location)
        self.schedule = _make_schedule(self.tenant, self.customer, template_order, next_run=RUN_DAY)
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])

    @patch(SHIFT_ENQUEUE)
    def test_shift_sends_one_mail_with_the_new_date(self, mock_enqueue: MagicMock) -> None:
        _closure(self.tenant, start=date(2026, 5, 10), end=date(2026, 5, 31))

        shift_past_closure(self.schedule)

        mock_enqueue.assert_called_once()
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "recurring_closure_shifted")
        self.assertEqual(kwargs["recipient"], "klant@example.com")
        self.assertEqual(kwargs["context_ids"]["new_date"], "2026-06-03")
        self.assertEqual(kwargs["context_ids"]["closed_date"], RUN_DAY.isoformat())

    @patch(SHIFT_ENQUEUE)
    def test_idempotency_key_hangs_on_schedule_and_new_date(self, mock_enqueue: MagicMock) -> None:
        _closure(self.tenant, start=date(2026, 5, 10), end=date(2026, 5, 31))

        shift_past_closure(self.schedule)

        self.assertEqual(
            mock_enqueue.call_args.kwargs["idempotency_key"],
            f"recurring-closure-shift:{self.schedule.id}:2026-06-03",
        )

    @patch(SHIFT_ENQUEUE)
    def test_repeated_calls_never_produce_a_second_mail(self, mock_enqueue: MagicMock) -> None:
        _closure(self.tenant, start=date(2026, 5, 10), end=date(2026, 5, 31))

        shift_past_closure(self.schedule)
        shift_past_closure(self.schedule)
        shift_past_closure(self.schedule)

        # Beurt 2 en 3 vinden een open dag en schuiven niets meer.
        mock_enqueue.assert_called_once()

    @patch(SHIFT_ENQUEUE)
    def test_no_shift_means_no_mail(self, mock_enqueue: MagicMock) -> None:
        shift_past_closure(self.schedule)  # open dag

        mock_enqueue.assert_not_called()

    @patch(SHIFT_ENQUEUE)
    def test_customer_without_email_gets_no_mail_and_no_crash(
        self, mock_enqueue: MagicMock
    ) -> None:
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        _closure(self.tenant, start=date(2026, 5, 10), end=date(2026, 5, 31))

        self.assertEqual(shift_past_closure(self.schedule), date(2026, 6, 3))

        mock_enqueue.assert_not_called()

    @patch(SHIFT_ENQUEUE)
    def test_task_args_carry_no_customer_data(self, mock_enqueue: MagicMock) -> None:
        _closure(self.tenant, start=date(2026, 5, 10), end=date(2026, 5, 31))

        shift_past_closure(self.schedule)

        context_ids = mock_enqueue.call_args.kwargs["context_ids"]
        self.assertEqual(set(context_ids), {"schedule_id", "closed_date", "new_date"})
        self.assertNotIn(self.customer.name, str(context_ids))


class ClosureShiftCustomerMailRenderTests(FrozenTimeMixin, MadeFlowTestCase):
    """De mail draagt de tekst van de bakker, maar alleen als die zichtbaar is."""

    def setUp(self) -> None:
        super().setUp()
        product = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.location = _make_pickup_location(self.tenant)
        template_order = _make_template_order(self.tenant, self.customer, product, self.location)
        self.schedule = _make_schedule(self.tenant, self.customer, template_order, next_run=RUN_DAY)

    def _render(self) -> tuple[str, str]:
        from notifications.email_queue._renderers import render_recurring_closure_shifted

        subject, html_body, _plain, _from = render_recurring_closure_shifted(
            self.tenant.id,
            {
                "schedule_id": self.schedule.id,
                "closed_date": RUN_DAY.isoformat(),
                "new_date": "2026-06-03",
            },
        )
        return subject, html_body

    def test_visible_closure_puts_the_bakers_text_in_the_mail(self) -> None:
        _closure(
            self.tenant,
            start=date(2026, 5, 10),
            end=date(2026, 5, 31),
            body="Wij zijn op familiebezoek in Friesland.",
            visible=True,
        )

        _subject, html_body = self._render()

        self.assertIn("Wij zijn op familiebezoek in Friesland.", html_body)

    def test_silent_closure_never_leaks_its_body_to_the_customer(self) -> None:
        _closure(
            self.tenant,
            start=date(2026, 5, 10),
            end=date(2026, 5, 31),
            body="Intern: Jan is ziek, niemand kan bakken.",
            visible=False,
        )

        _subject, html_body = self._render()

        self.assertNotIn("Jan is ziek", html_body)
        self.assertIn("We zijn die dag gesloten.", html_body)

    def test_body_with_html_arrives_as_readable_text(self) -> None:
        _closure(
            self.tenant,
            start=date(2026, 5, 10),
            end=date(2026, 5, 31),
            body="<script>alert('x')</script> Tot ziens!",
            visible=True,
        )

        _subject, html_body = self._render()

        self.assertNotIn("<script>", html_body)
        self.assertIn("&lt;script&gt;", html_body)

    def test_mail_names_both_dates(self) -> None:
        _closure(self.tenant, start=date(2026, 5, 10), end=date(2026, 5, 31), visible=True)

        subject, html_body = self._render()

        self.assertIn("schuift op", subject)
        self.assertIn("13 mei 2026", html_body)
        self.assertIn("3 juni 2026", html_body)


class BezorgafspraakSchuiftOpBijTenantbredeSluitingTests(FrozenTimeMixin, MadeFlowTestCase):
    """Een bezorgafspraak heeft geen afhaalpunt, maar wel met sluitingen te maken.

    Tot 8 sep 2026 sloeg `shift_past_closure` een afspraak zonder afhaalpunt
    stil over. Voor een bezorgafspraak betekende dat: eeuwig blijven staan op
    een dag waarop de bakkerij dicht is.
    """

    def setUp(self) -> None:
        super().setUp()
        self.product = _make_product(self.tenant, self.vat_laag, self.price_category)
        _make_shipping_product(self.tenant, self.vat_laag, self.price_category)
        bron = _make_delivery_template_order(self.tenant, self.customer, self.product)
        self.schedule = _make_schedule(self.tenant, self.customer, bron, next_run=RUN_DAY)

    @patch(SHIFT_ENQUEUE, MagicMock())
    def test_tenantbrede_sluiting_schuift_de_bezorgafspraak_door(self) -> None:
        _closure(self.tenant, start=RUN_DAY, end=RUN_DAY)

        nieuwe_datum = shift_past_closure(self.schedule)

        self.assertEqual(nieuwe_datum, RUN_DAY + timedelta(days=7))
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, RUN_DAY + timedelta(days=7))

    @patch(SHIFT_ENQUEUE, MagicMock())
    def test_sluiting_van_een_afhaalpunt_raakt_de_bezorgafspraak_niet(self) -> None:
        locatie = _make_pickup_location(self.tenant, name="Alleen dit afhaalpunt")
        _closure(self.tenant, start=RUN_DAY, end=RUN_DAY, locations=[locatie])

        self.assertIsNone(shift_past_closure(self.schedule))
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, RUN_DAY)

    @patch(SHIFT_ENQUEUE, MagicMock())
    def test_open_dag_laat_de_bezorgafspraak_staan(self) -> None:
        self.assertIsNone(shift_past_closure(self.schedule))
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, RUN_DAY)


class AfspraakZonderSjabloonBlijftFailClosedTests(FrozenTimeMixin, MadeFlowTestCase):
    """Zonder sjabloon kan er geen order komen, dus verzetten we ook niets.

    Een afhaalsjabloon zonder afhaalpunt kan sinds migratie 0012 niet meer
    bestaan (de CheckConstraint verbiedt hem), dus die vorm valt hier niet meer
    te testen. Wat overblijft is de oude dode afspraak met `template=None`.
    """

    @patch(SHIFT_ENQUEUE, MagicMock())
    def test_afspraak_zonder_sjabloon_wordt_niet_verzet(self) -> None:
        product = _make_product(self.tenant, self.vat_laag, self.price_category)
        locatie = _make_pickup_location(self.tenant)
        bron = _make_template_order(self.tenant, self.customer, product, locatie)
        schedule = _make_schedule(self.tenant, self.customer, bron, next_run=RUN_DAY)
        schedule.template = None
        schedule.save(update_fields=["template"])
        _closure(self.tenant, start=RUN_DAY, end=RUN_DAY)

        self.assertIsNone(shift_past_closure(schedule))
        schedule.refresh_from_db()
        self.assertEqual(schedule.next_run_date, RUN_DAY)
