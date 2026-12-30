"""Sluiting ruimt klaarstaande herhaal-bestellingen op (PLAN_HERHALING_INCASSO COMMIT_9).

Het scenario dat dit oplost: de bestelling stond al klaar en de bakker zet
daarna de sluiting. Zonder deze opruiming zou er brood op de lijst blijven staan
voor een dag dat de winkel dicht is, en bij automatische incasso zou daar ook
nog geld voor worden afgeschreven.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from announcements.models import Announcement
from core.models.activity import ActivityLog
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from products.models import Product, ProductPrice
from recurring_orders.models import OrderSchedule, ScheduleOrderLink
from recurring_orders.services.closure_cancel import (
    after_closure_saved,
    cancel_recurring_orders_in_closure,
)
from recurring_orders.services.create import create_schedule

RUN_DAY = date(2026, 5, 8)


class ClosureCancelTests(FrozenTimeMixin, MadeFlowTestCase):
    """Wat er wel en niet wordt geannuleerd."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="De Lindehoeve", address="Lindeweg 3, Teststad"
        )
        self.andere_locatie = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", address="Dorpsstraat 1, Teststad"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Lebrain", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("8.00")
        )
        self.schedule = self._maak_schedule()
        self.order = self._maak_herhaal_order(self.schedule, RUN_DAY, self.location)

    def _maak_schedule(self) -> OrderSchedule:
        template_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("8.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 5, 1),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=template_order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("8.00"),
            total_price=Decimal("8.00"),
            total_tax=Decimal("0.66"),
            tax_rate=Decimal("0.0900"),
        )
        schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=RUN_DAY,
            created_by_tenant=True,
        )
        schedule.refresh_from_db()
        return schedule

    def _maak_herhaal_order(
        self, schedule: OrderSchedule, run_date: date, location: PickupLocation
    ) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("8.72"),
            fulfilment_type="pickup",
            pickup_date=run_date,
            pickup_location=location,
        )
        ScheduleOrderLink.objects.create(schedule=schedule, order=order, run_date=run_date)
        return order

    def _sluiting(
        self, *, locaties: list[PickupLocation] | None = None, actief: bool = True
    ) -> Announcement:
        closure = Announcement.objects.create(
            tenant=self.tenant,
            title="Vakantie",
            body="Wij zijn gesloten.",
            start_date=date(2026, 5, 7),
            end_date=date(2026, 5, 9),
            blocks_orders=True,
            is_active=actief,
        )
        if locaties:
            closure.pickup_locations.set(locaties)
        return closure

    def test_klaarstaande_order_in_de_sluiting_vervalt(self) -> None:
        """Het gat: de order stond al klaar, de sluiting kwam erna."""
        self._sluiting()

        summary = cancel_recurring_orders_in_closure(self.tenant)

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "cancelled")
        self.assertEqual(summary.order_count, 1)
        self.assertEqual(summary.per_schedule[0].dates, [RUN_DAY])

    def test_annulering_komt_in_de_audit_trail(self) -> None:
        self._sluiting()
        cancel_recurring_orders_in_closure(self.tenant)
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant,
                action="recurring_order_cancelled_by_closure",
                target_id=self.order.pk,
            ).exists()
        )

    def test_order_buiten_de_sluiting_blijft_staan(self) -> None:
        self._sluiting()
        buiten = self._maak_herhaal_order(self.schedule, date(2026, 5, 15), self.location)

        cancel_recurring_orders_in_closure(self.tenant)

        buiten.refresh_from_db()
        self.assertEqual(buiten.status, "processing")

    def test_sluiting_op_een_andere_locatie_raakt_deze_order_niet(self) -> None:
        self._sluiting(locaties=[self.andere_locatie])

        cancel_recurring_orders_in_closure(self.tenant)

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "processing")

    def test_afgehaalde_order_wordt_nooit_geannuleerd(self) -> None:
        """Misbruikscenario: wat al bij de klant is, blijft van de klant."""
        Order.objects.filter(pk=self.order.pk).update(status="completed")
        self._sluiting()

        cancel_recurring_orders_in_closure(self.tenant)

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "completed")

    def test_gewone_order_wordt_niet_aangeraakt(self) -> None:
        los = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            fulfilment_type="pickup",
            pickup_date=RUN_DAY,
            pickup_location=self.location,
        )
        self._sluiting()

        cancel_recurring_orders_in_closure(self.tenant)

        los.refresh_from_db()
        self.assertEqual(los.status, "processing")

    def test_tweede_ronde_annuleert_niets_extra(self) -> None:
        self._sluiting()
        cancel_recurring_orders_in_closure(self.tenant)

        tweede = cancel_recurring_orders_in_closure(self.tenant)

        self.assertEqual(tweede.order_count, 0)

    def test_niet_blokkerende_mededeling_raakt_niets(self) -> None:
        Announcement.objects.create(
            tenant=self.tenant,
            title="Nieuwe broodsoort",
            body="Vanaf maandag.",
            start_date=date(2026, 5, 7),
            end_date=date(2026, 5, 9),
            blocks_orders=False,
            is_active=True,
        )

        cancel_recurring_orders_in_closure(self.tenant)

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "processing")

    def test_uitgeschakelde_sluiting_raakt_niets(self) -> None:
        self._sluiting(actief=False)

        cancel_recurring_orders_in_closure(self.tenant)

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "processing")

    def test_fout_bij_opruimen_laat_de_mededeling_staan(self) -> None:
        """after_closure_saved is fail-open: het opslaan mag nooit klappen."""
        from unittest.mock import patch

        with patch(
            "recurring_orders.services.closure_cancel.cancel_recurring_orders_in_closure",
            side_effect=RuntimeError("stuk"),
        ):
            self.assertIsNone(after_closure_saved(self.tenant))

    def test_een_onannuleerbare_bestelling_stopt_de_ronde_niet(self) -> None:
        """Gelockte productiebatch: de rest wordt gewoon opgeruimd en de bakker hoort het."""
        from unittest.mock import patch

        from orders.services.order_status import InvalidTransitionError

        tweede = self._maak_herhaal_order(self.schedule, date(2026, 5, 9), self.location)
        self._sluiting()

        with patch(
            "orders.services.order_cancel.OrderCancelService.cancel",
            side_effect=[InvalidTransitionError("batch gelockt"), None],
        ):
            summary = cancel_recurring_orders_in_closure(self.tenant)

        self.assertEqual(summary.failed, 1)
        self.assertEqual(summary.order_count, 1)
        tweede.refresh_from_db()
        self.assertEqual(tweede.pickup_date, date(2026, 5, 9))

    def test_bestelling_in_het_verleden_wordt_niet_meer_gescand(self) -> None:
        """Een sluiting ruimt alleen op wat nog moet komen."""
        oud = self._maak_herhaal_order(self.schedule, date(2026, 4, 10), self.location)
        Announcement.objects.create(
            tenant=self.tenant,
            title="Oude sluiting",
            body="Dicht.",
            start_date=date(2026, 4, 9),
            end_date=date(2026, 4, 11),
            blocks_orders=True,
            is_active=True,
        )

        cancel_recurring_orders_in_closure(self.tenant)

        oud.refresh_from_db()
        self.assertEqual(oud.status, "processing")


class ClosureCancelTenantIsolationTests(FrozenTimeMixin, TwoTenantTestCase):
    """Een sluiting van de ene bakkerij raakt de andere niet."""

    def test_sluiting_van_a_laat_orders_van_b_staan(self) -> None:
        locatie_b = PickupLocation.objects.create(
            tenant=self.other_tenant, name="Winkel B", address="Straat 2, Stad"
        )
        product_b = Product.objects.create(
            tenant=self.other_tenant,
            name="Brood B",
            vat_category=self.other_vat_laag,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=product_b, category=self.other_price_category, price=Decimal("4.00")
        )
        template_b = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("4.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 5, 1),
            pickup_location=locatie_b,
        )
        OrderLine.objects.create(
            order=template_b,
            product=product_b,
            quantity=1,
            unit_price=Decimal("4.00"),
            total_price=Decimal("4.00"),
            total_tax=Decimal("0.33"),
            tax_rate=Decimal("0.0900"),
        )
        schedule_b = create_schedule(
            tenant=self.other_tenant,
            customer=self.other_customer,
            template_order=template_b,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=RUN_DAY,
            created_by_tenant=True,
        )
        order_b = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("4.36"),
            fulfilment_type="pickup",
            pickup_date=RUN_DAY,
            pickup_location=locatie_b,
        )
        ScheduleOrderLink.objects.create(schedule=schedule_b, order=order_b, run_date=RUN_DAY)
        Announcement.objects.create(
            tenant=self.tenant,
            title="Vakantie",
            body="Dicht.",
            start_date=date(2026, 5, 7),
            end_date=date(2026, 5, 9),
            blocks_orders=True,
            is_active=True,
        )

        cancel_recurring_orders_in_closure(self.tenant)

        order_b.refresh_from_db()
        self.assertEqual(order_b.status, "processing")


class ClosureCancelHookTests(FrozenTimeMixin, MadeFlowTestCase):
    """Het opslaan en aanzetten van een sluiting ruimt meteen op."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="De Lindehoeve", address="Lindeweg 3, Teststad"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Lebrain", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("8.00")
        )

    def test_aanzetten_van_een_sluiting_ruimt_op(self) -> None:
        from unittest.mock import patch

        closure = Announcement.objects.create(
            tenant=self.tenant,
            title="Vakantie",
            body="Dicht.",
            start_date=date(2026, 5, 7),
            end_date=date(2026, 5, 9),
            blocks_orders=True,
            is_active=False,
        )
        with patch(
            "recurring_orders.services.closure_cancel.cancel_recurring_orders_in_closure"
        ) as mock_cancel:
            response = self.client.post(
                "/settings/mededelingen/",
                {"action": "toggle", "pk": closure.pk},
                HTTP_HOST=self.tenant.domain or "testserver",
            )
        self.assertIn(response.status_code, (200, 302))
        mock_cancel.assert_called_once()

    def test_niet_blokkerende_mededeling_ruimt_niet_op(self) -> None:
        from unittest.mock import patch

        melding = Announcement.objects.create(
            tenant=self.tenant,
            title="Nieuw brood",
            body="Vanaf maandag.",
            start_date=date(2026, 5, 7),
            end_date=date(2026, 5, 9),
            blocks_orders=False,
            is_active=False,
        )
        with patch(
            "recurring_orders.services.closure_cancel.cancel_recurring_orders_in_closure"
        ) as mock_cancel:
            self.client.post(
                "/settings/mededelingen/",
                {"action": "toggle", "pk": melding.pk},
                HTTP_HOST=self.tenant.domain or "testserver",
            )
        mock_cancel.assert_not_called()


class ClosureCancelBezorgingTests(FrozenTimeMixin, MadeFlowTestCase):
    """Een klaarstaande bezorgorder vervalt op dezelfde manier als een afhaalorder.

    Een bezorgorder heeft geen afhaaldatum en geen afhaalpunt. De datum komt
    daarom uit `Order.fulfilment_date` en de sluitingscheck loopt met
    `location=None`, wat "alleen tenantbrede sluitingen" betekent.
    """

    def setUp(self) -> None:
        super().setUp()
        self.locatie = PickupLocation.objects.create(
            tenant=self.tenant, name="De Lindehoeve", address="Lindeweg 3, Teststad"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Lebrain", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("8.00")
        )
        self.schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self._bezorgorder(RUN_DAY),
            frequency="weekly",
            start_date=RUN_DAY,
            next_run_date=RUN_DAY,
            created_by_tenant=True,
        )
        self.order = self._bezorgorder(RUN_DAY)
        ScheduleOrderLink.objects.create(schedule=self.schedule, order=self.order, run_date=RUN_DAY)

    def _bezorgorder(self, bezorgdatum: date) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("8.72"),
            fulfilment_type="delivery",
            delivery_date=bezorgdatum,
            shipping_address_1="Keukenstraat 4",
            shipping_postcode="1234 AB",
            shipping_city="Teststad",
        )

    def _sluiting(self, *, locaties: list[PickupLocation] | None = None) -> Announcement:
        closure = Announcement.objects.create(
            tenant=self.tenant,
            title="Vakantie",
            body="Wij zijn gesloten.",
            start_date=date(2026, 5, 7),
            end_date=date(2026, 5, 9),
            blocks_orders=True,
        )
        if locaties:
            closure.pickup_locations.set(locaties)
        return closure

    def test_bezorgorder_in_een_tenantbrede_sluiting_vervalt(self) -> None:
        self._sluiting()

        summary = cancel_recurring_orders_in_closure(self.tenant)

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "cancelled")
        self.assertEqual(summary.order_count, 1)
        self.assertEqual(summary.per_schedule[0].dates, [RUN_DAY])

    def test_sluiting_van_een_afhaalpunt_laat_de_bezorgorder_staan(self) -> None:
        self._sluiting(locaties=[self.locatie])

        cancel_recurring_orders_in_closure(self.tenant)

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "processing")

    def test_bezorgorder_buiten_de_sluiting_blijft_staan(self) -> None:
        self._sluiting()
        buiten = self._bezorgorder(date(2026, 5, 15))
        ScheduleOrderLink.objects.create(
            schedule=self.schedule, order=buiten, run_date=date(2026, 5, 15)
        )

        cancel_recurring_orders_in_closure(self.tenant)

        buiten.refresh_from_db()
        self.assertEqual(buiten.status, "processing")

    def test_verzette_bezorgdatum_telt_zwaarder_dan_de_run_datum(self) -> None:
        """De bakker verzette de bezorging de sluiting uit; dan blijft hij staan.

        De koppeling houdt de oorspronkelijke run-datum vast. Wie daarop kijkt in
        plaats van op de bezorgdatum annuleert een bestelling die allang buiten
        de sluiting is gezet.
        """
        self._sluiting()
        self.order.delivery_date = date(2026, 5, 15)
        self.order.save(update_fields=["delivery_date"])

        cancel_recurring_orders_in_closure(self.tenant)

        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "processing")
