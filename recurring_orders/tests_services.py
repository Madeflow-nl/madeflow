"""Service-tests voor recurring_orders.services: business rules fail-closed."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import IntegrityError
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order, PickupLocation
from products.models import Product
from recurring_orders.models import OrderSchedule, ScheduleOrderLink
from recurring_orders.services import (
    ScheduleValidationError,
    create_schedule,
    pause_schedule,
    resume_schedule,
    stop_schedule,
    update_schedule,
)
from recurring_orders.services.template_edit import (
    dichtstbijzijnde_afhaal,
    klaarstaande_afhalen,
    verhuist_mee,
)


def _make_template_order(tenant: Tenant, customer: Customer) -> Order:
    """Een afhaalbestelling met afhaalpunt: het enige soort dat een herhaling draagt."""
    location, _ = PickupLocation.objects.get_or_create(
        tenant=tenant,
        name="Bakkerij",
        defaults={"address": "Teststraat 1, 1234 AB Teststad"},
    )
    return Order.objects.create(
        tenant=tenant,
        customer=customer,
        order_date=timezone.now(),
        status="processing",
        total=Decimal("25.00"),
        fulfilment_type="pickup",
        pickup_location=location,
    )


def _make_customer_account(
    user: User, customer: Customer, tenant: Tenant, *, allows: bool
) -> CustomerAccount:
    return CustomerAccount.objects.create(
        user=user,
        customer=customer,
        tenant=tenant,
        allows_on_account=allows,
    )


class CreateScheduleHappyPathTests(MadeFlowTestCase):
    """create_schedule happy path."""

    def setUp(self) -> None:
        super().setUp()
        self.template_order = _make_template_order(self.tenant, self.customer)
        self.tomorrow = timezone.localdate() + timedelta(days=1)
        _make_customer_account(self.user, self.customer, self.tenant, allows=True)

    def test_tenant_initiated_weekly(self) -> None:
        schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=self.tomorrow,
            created_by_tenant=True,
        )
        self.assertEqual(schedule.frequency, "weekly")
        self.assertEqual(schedule.next_run_date, self.tomorrow)
        self.assertTrue(schedule.is_active)
        self.assertTrue(schedule.created_by_tenant)

    def test_klant_initiated_with_allows_on_account(self) -> None:
        schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=self.tomorrow,
            created_by_tenant=False,
        )
        self.assertFalse(schedule.created_by_tenant)

    def test_specific_weekdays_with_mask(self) -> None:
        schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="specific_weekdays",
            weekday_mask=[0, 3],
            interval_days=None,
            start_date=self.tomorrow,
            created_by_tenant=True,
        )
        self.assertEqual(schedule.weekday_mask, [0, 3])

    def test_custom_interval_with_days(self) -> None:
        schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="custom_interval",
            weekday_mask=[],
            interval_days=10,
            start_date=self.tomorrow,
            created_by_tenant=True,
        )
        self.assertEqual(schedule.interval_days, 10)

    def test_start_date_after_source_pickup_succeeds(self) -> None:
        pickup_date = timezone.localdate() + timedelta(days=7)
        self.template_order.pickup_date = pickup_date
        self.template_order.save(update_fields=["pickup_date"])

        schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=pickup_date + timedelta(days=1),
            created_by_tenant=True,
        )

        self.assertEqual(schedule.start_date, pickup_date + timedelta(days=1))


class CreateScheduleValidationTests(MadeFlowTestCase):
    """create_schedule raised ScheduleValidationError bij business-rule overtreding."""

    def setUp(self) -> None:
        super().setUp()
        self.template_order = _make_template_order(self.tenant, self.customer)
        self.tomorrow = timezone.localdate() + timedelta(days=1)

    def _account(self, *, allows: bool) -> None:
        _make_customer_account(self.user, self.customer, self.tenant, allows=allows)

    def test_klant_initiated_without_allows_on_account_raises(self) -> None:
        self._account(allows=False)
        with self.assertRaises(ScheduleValidationError):
            create_schedule(
                tenant=self.tenant,
                customer=self.customer,
                template_order=self.template_order,
                frequency="weekly",
                weekday_mask=[],
                interval_days=None,
                start_date=self.tomorrow,
                created_by_tenant=False,
            )

    def test_klant_initiated_without_any_account_raises(self) -> None:
        with self.assertRaises(ScheduleValidationError):
            create_schedule(
                tenant=self.tenant,
                customer=self.customer,
                template_order=self.template_order,
                frequency="weekly",
                weekday_mask=[],
                interval_days=None,
                start_date=self.tomorrow,
                created_by_tenant=False,
            )

    def test_tenant_initiated_without_allows_on_account_succeeds(self) -> None:
        self._account(allows=False)
        schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=self.tomorrow,
            created_by_tenant=True,
        )
        self.assertTrue(schedule.created_by_tenant)

    def test_specific_weekdays_empty_mask_raises(self) -> None:
        self._account(allows=True)
        with self.assertRaises(ScheduleValidationError):
            create_schedule(
                tenant=self.tenant,
                customer=self.customer,
                template_order=self.template_order,
                frequency="specific_weekdays",
                weekday_mask=[],
                interval_days=None,
                start_date=self.tomorrow,
                created_by_tenant=True,
            )

    def test_custom_interval_without_days_raises(self) -> None:
        self._account(allows=True)
        with self.assertRaises(ScheduleValidationError):
            create_schedule(
                tenant=self.tenant,
                customer=self.customer,
                template_order=self.template_order,
                frequency="custom_interval",
                weekday_mask=[],
                interval_days=None,
                start_date=self.tomorrow,
                created_by_tenant=True,
            )

    def test_start_date_in_past_raises(self) -> None:
        self._account(allows=True)
        yesterday = timezone.localdate() - timedelta(days=1)
        with self.assertRaises(ScheduleValidationError):
            create_schedule(
                tenant=self.tenant,
                customer=self.customer,
                template_order=self.template_order,
                frequency="weekly",
                weekday_mask=[],
                interval_days=None,
                start_date=yesterday,
                created_by_tenant=True,
            )

    def test_start_date_equal_to_or_before_source_pickup_raises(self) -> None:
        pickup_date = timezone.localdate() + timedelta(days=7)
        self.template_order.pickup_date = pickup_date
        self.template_order.save(update_fields=["pickup_date"])

        for start_date in (pickup_date, pickup_date - timedelta(days=1)):
            with (
                self.subTest(start_date=start_date),
                self.assertRaisesRegex(
                    ScheduleValidationError,
                    "start_date moet na de afhaal- of bezorgdatum van de bronbestelling liggen",
                ),
            ):
                create_schedule(
                    tenant=self.tenant,
                    customer=self.customer,
                    template_order=self.template_order,
                    frequency="weekly",
                    weekday_mask=[],
                    interval_days=None,
                    start_date=start_date,
                    created_by_tenant=True,
                )

    def test_template_order_customer_mismatch_raises(self) -> None:
        self._account(allows=True)
        other_customer = Customer.objects.create(
            tenant=self.tenant,
            name="Andere Klant Zelfde Tenant",
            email="andere@example.com",
        )
        order_van_andere = _make_template_order(self.tenant, other_customer)
        with self.assertRaises(ScheduleValidationError):
            create_schedule(
                tenant=self.tenant,
                customer=self.customer,
                template_order=order_van_andere,
                frequency="weekly",
                weekday_mask=[],
                interval_days=None,
                start_date=self.tomorrow,
                created_by_tenant=True,
            )

    def test_gelijktijdig_duplicaat_wordt_validation_error(self) -> None:
        with (
            patch(
                "recurring_orders.services.create._schedule_already_exists",
                side_effect=[False, True],
            ),
            patch(
                "recurring_orders.services.create.OrderSchedule.objects.create",
                side_effect=IntegrityError("unique constraint"),
            ),
            self.assertRaisesRegex(ScheduleValidationError, "Er bestaat al een herhaling"),
        ):
            create_schedule(
                tenant=self.tenant,
                customer=self.customer,
                template_order=self.template_order,
                frequency="weekly",
                weekday_mask=[],
                interval_days=None,
                start_date=self.tomorrow,
                created_by_tenant=True,
            )


class CreateScheduleCrossTenantTests(TwoTenantTestCase):
    """Tenant-mismatch op template_order raised ScheduleValidationError."""

    def test_template_order_tenant_mismatch_raises(self) -> None:
        tomorrow = timezone.localdate() + timedelta(days=1)
        order_van_andere_tenant = _make_template_order(self.other_tenant, self.other_customer)
        with self.assertRaises(ScheduleValidationError):
            create_schedule(
                tenant=self.tenant,
                customer=self.customer,
                template_order=order_van_andere_tenant,
                frequency="weekly",
                weekday_mask=[],
                interval_days=None,
                start_date=tomorrow,
                created_by_tenant=True,
            )


class UpdateScheduleStartDateTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.pickup_date = timezone.localdate() + timedelta(days=7)
        self.template_order = _make_template_order(self.tenant, self.customer)
        self.template_order.pickup_date = self.pickup_date
        self.template_order.save(update_fields=["pickup_date"])
        self.schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            start_date=self.pickup_date + timedelta(days=7),
            next_run_date=self.pickup_date + timedelta(days=7),
            created_by_tenant=True,
        )

    def test_update_rejects_start_date_equal_to_source_pickup(self) -> None:
        with self.assertRaises(ScheduleValidationError):
            update_schedule(self.schedule, start_date=self.pickup_date)

    def test_legacy_schedule_without_source_order_can_still_update(self) -> None:
        self.schedule.template_order = None
        self.schedule.save(update_fields=["template_order"])
        new_start = self.pickup_date + timedelta(days=1)

        updated = update_schedule(self.schedule, start_date=new_start)

        self.assertEqual(updated.start_date, new_start)


class PauseResumeStopTests(MadeFlowTestCase):
    """pause/resume/stop state-transities en validatie."""

    def setUp(self) -> None:
        super().setUp()
        self.template_order = _make_template_order(self.tenant, self.customer)
        tomorrow = timezone.localdate() + timedelta(days=1)
        self.schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            start_date=tomorrow,
            next_run_date=tomorrow,
            created_by_tenant=True,
        )

    def test_pause_sets_paused_until(self) -> None:
        until = timezone.localdate() + timedelta(days=14)
        pause_schedule(self.schedule, until_date=until)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.paused_until, until)
        self.assertTrue(self.schedule.is_active)

    def test_pause_in_past_raises(self) -> None:
        yesterday = timezone.localdate() - timedelta(days=1)
        with self.assertRaises(ScheduleValidationError):
            pause_schedule(self.schedule, until_date=yesterday)

    def test_resume_clears_paused_until(self) -> None:
        self.schedule.paused_until = timezone.localdate() + timedelta(days=7)
        self.schedule.save(update_fields=["paused_until"])
        resume_schedule(self.schedule)
        self.schedule.refresh_from_db()
        self.assertIsNone(self.schedule.paused_until)

    def test_stop_sets_is_active_false(self) -> None:
        stop_schedule(self.schedule)
        self.schedule.refresh_from_db()
        self.assertFalse(self.schedule.is_active)
        # Gestopt = allebei uit. Blijft awaiting_confirmation staan, dan zou de
        # herhaling als "wacht nog" gelezen worden en alsnog kunnen herleven.
        self.assertFalse(self.schedule.awaiting_confirmation)

    def test_resume_writes_activity_log(self) -> None:
        from core.models import ActivityLog

        self.schedule.paused_until = timezone.localdate() + timedelta(days=7)
        self.schedule.save(update_fields=["paused_until"])
        resume_schedule(self.schedule, actor_user=self.user)
        entry = ActivityLog.objects.filter(
            tenant=self.tenant,
            action="recurring_schedule_resumed",
            target_type="order_schedule",
            target_id=self.schedule.pk,
        ).first()
        self.assertIsNotNone(entry)
        assert entry is not None  # mypy narrowing
        self.assertEqual(entry.actor, self.user)

    def test_stop_writes_activity_log(self) -> None:
        from core.models import ActivityLog

        stop_schedule(self.schedule, actor_user=self.user)
        entry = ActivityLog.objects.filter(
            tenant=self.tenant,
            action="recurring_schedule_stopped",
            target_type="order_schedule",
            target_id=self.schedule.pk,
        ).first()
        self.assertIsNotNone(entry)
        assert entry is not None  # mypy narrowing
        self.assertEqual(entry.actor, self.user)


class CreateScheduleWeigeringenTests(MadeFlowTestCase):
    """Wat een afspraak wel en niet mag dragen, en met welke reden hij weigert.

    Tot 1 sep 2026 werd een onmogelijke afspraak stil aangemaakt met
    `template=None` en genereerde hij nooit iets. Nu weigert hij luid, met een
    reden die de klant kan lezen. Sinds bezorgen kan is een bezorgbestelling
    geen weigering meer op zichzelf: geweigerd wordt een toonbankverkoop, een
    bezorging zonder bruikbaar adres, en een bezorging bij een bakkerij zonder
    verzendkostenproduct.
    """

    def setUp(self) -> None:
        super().setUp()
        self.tomorrow = timezone.localdate() + timedelta(days=1)
        _make_customer_account(self.user, self.customer, self.tenant, allows=True)
        self.location, _ = PickupLocation.objects.get_or_create(
            tenant=self.tenant,
            name="Bakkerij",
            defaults={"address": "Teststraat 1, 1234 AB Teststad"},
        )

    def _create(self, order: Order) -> OrderSchedule:
        return create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=self.tomorrow,
            created_by_tenant=True,
        )

    def _order(self, **velden: object) -> Order:
        basis: dict[str, object] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "order_date": timezone.now(),
            "status": "processing",
            "total": Decimal("25.00"),
        }
        basis.update(velden)
        return Order.objects.create(**basis)

    def test_toonbankverkoop_wordt_geweigerd_met_leesbare_reden(self) -> None:
        order = self._order(fulfilment_type="counter")
        with self.assertRaises(ScheduleValidationError) as ctx:
            self._create(order)
        self.assertIn("verkoop aan de toonbank", str(ctx.exception))

    def test_bezorging_zonder_adres_wordt_geweigerd_met_leesbare_reden(self) -> None:
        order = self._order(fulfilment_type="delivery")
        with self.assertRaises(ScheduleValidationError) as ctx:
            self._create(order)
        self.assertIn("nergens een bezorgadres", str(ctx.exception))

    def test_bezorging_zonder_verzendkostenproduct_wordt_geweigerd(self) -> None:
        order = self._order(
            fulfilment_type="delivery",
            shipping_address_1="Keukenstraat 4",
            shipping_postcode="1234 AB",
            shipping_city="Teststad",
        )
        with self.assertRaises(ScheduleValidationError) as ctx:
            self._create(order)
        self.assertIn("verzendkostenproduct", str(ctx.exception))

    def test_afhaalbestelling_zonder_afhaalpunt_wordt_geweigerd(self) -> None:
        order = self._order(fulfilment_type="pickup", pickup_location=None)
        with self.assertRaises(ScheduleValidationError) as ctx:
            self._create(order)
        self.assertIn("geen afhaalpunt", str(ctx.exception))

    def test_afhaalbestelling_met_afhaalpunt_gaat_gewoon_door(self) -> None:
        order = self._order(fulfilment_type="pickup", pickup_location=self.location)
        schedule = self._create(order)
        self.assertIsNotNone(schedule.template_id)

    def test_weigering_laat_geen_halve_afspraak_achter(self) -> None:
        order = self._order(fulfilment_type="counter")
        with self.assertRaises(ScheduleValidationError):
            self._create(order)
        self.assertFalse(OrderSchedule.objects.filter(template_order=order).exists())


class StartdatumOpEenBezorgbestellingTests(MadeFlowTestCase):
    """De startdatum-grendel sloeg bij bezorgen stil over.

    Een bezorgorder heeft geen afhaaldatum, dus de oude vergelijking op
    `pickup_date` liet elke startdatum door. Een startdatum op de bezorgdag van
    de bronbestelling levert dan een tweede bestelling voor diezelfde dag.
    """

    def setUp(self) -> None:
        super().setUp()
        _make_customer_account(self.user, self.customer, self.tenant, allows=True)
        self.bezorgdatum = timezone.localdate() + timedelta(days=7)
        Product.objects.create(
            tenant=self.tenant,
            name="Bezorgkosten",
            vat_category=self.vat_laag,
            is_active=True,
            is_shipping_fee=True,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            status="processing",
            total=Decimal("25.00"),
            fulfilment_type="delivery",
            delivery_date=self.bezorgdatum,
            shipping_address_1="Keukenstraat 4",
            shipping_postcode="1234 AB",
            shipping_city="Teststad",
        )

    def _create(self, start_date: date) -> OrderSchedule:
        return create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=start_date,
            created_by_tenant=True,
        )

    def test_startdatum_op_de_bezorgdag_wordt_geweigerd(self) -> None:
        with self.assertRaises(ScheduleValidationError) as ctx:
            self._create(self.bezorgdatum)
        self.assertIn("bezorgdatum", str(ctx.exception))

    def test_startdatum_voor_de_bezorgdag_wordt_geweigerd(self) -> None:
        with self.assertRaises(ScheduleValidationError):
            self._create(self.bezorgdatum - timedelta(days=1))

    def test_startdatum_na_de_bezorgdag_mag(self) -> None:
        schedule = self._create(self.bezorgdatum + timedelta(days=1))

        self.assertEqual(schedule.start_date, self.bezorgdatum + timedelta(days=1))


class VerhuistMeeTests(FrozenTimeMixin, MadeFlowTestCase):
    """De regel die bepaalt welke levering de klant bedoelt.

    Hij verzet wat het dichtst bij zijn keuze ligt. Die afstandsregel verving een
    model met ritme-periodes dat bij een afspraak op alleen zaterdag de
    klaarstaande bestelling volledig miste, en bij een maandelijkse afspraak juist
    een bestelling meeverhuisde die had moeten blijven staan.
    """

    def _schedule(
        self, frequency: str, next_run: date, mask: list[int] | None = None
    ) -> OrderSchedule:
        return OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            frequency=frequency,
            weekday_mask=mask or [],
            interval_days=None,
            start_date=date(2026, 5, 2),
            next_run_date=next_run,
        )

    def _link(self, schedule: OrderSchedule, run_date: date) -> ScheduleOrderLink:
        return ScheduleOrderLink.objects.create(
            schedule=schedule,
            order=_make_template_order(self.tenant, self.customer),
            run_date=run_date,
        )

    def test_dag_naast_de_bestelling_verhuist_mee(self) -> None:
        """Het geval van een bakkerij: zaterdag klaar, klant kiest de zondag erna."""
        schedule = self._schedule("weekly", date(2026, 5, 16))
        link = self._link(schedule, date(2026, 5, 9))

        self.assertTrue(verhuist_mee(schedule, link, date(2026, 5, 10)))

    def test_dag_bij_de_geplande_keer_laat_de_bestelling_staan(self) -> None:
        schedule = self._schedule("weekly", date(2026, 5, 16))
        link = self._link(schedule, date(2026, 5, 9))

        self.assertFalse(verhuist_mee(schedule, link, date(2026, 5, 17)))

    def test_eerdere_dag_bij_een_afspraak_op_alleen_zaterdag(self) -> None:
        """Donderdag ligt dichter bij zaterdag 9 mei dan bij zaterdag 16 mei."""
        schedule = self._schedule("specific_weekdays", date(2026, 5, 16), mask=[5])
        link = self._link(schedule, date(2026, 5, 9))

        self.assertTrue(verhuist_mee(schedule, link, date(2026, 5, 7)))

    def test_maandelijks_laat_de_bestelling_van_vorige_maand_staan(self) -> None:
        """6 juni ligt 28 dagen van 9 mei en 3 dagen van de geplande 9 juni."""
        schedule = self._schedule("monthly", date(2026, 6, 9))
        link = self._link(schedule, date(2026, 5, 9))

        self.assertFalse(verhuist_mee(schedule, link, date(2026, 6, 6)))

    def test_dichtstbijzijnde_van_twee_wint(self) -> None:
        schedule = self._schedule("weekly", date(2026, 5, 23))
        self._link(schedule, date(2026, 5, 9))
        dichtbij = self._link(schedule, date(2026, 5, 16))

        gevonden = dichtstbijzijnde_afhaal(schedule, date(2026, 5, 15))

        assert gevonden is not None
        self.assertEqual(gevonden.pk, dichtbij.pk)


class KlaarstaandeAfhalenTests(FrozenTimeMixin, MadeFlowTestCase):
    """`klaarstaande_afhalen`: wat er nog echt aankomt.

    Een `ScheduleOrderLink` wordt nergens opgeruimd, ook niet als de bestelling
    erbij wordt geannuleerd. Zonder statusfilter leest het verzetten een
    geannuleerde afhaal als "deze periode is al geleverd" en schuift de afspraak
    over een periode heen waarin de klant juist niets krijgt.
    """

    SATURDAY = date(2026, 5, 9)

    def setUp(self) -> None:
        super().setUp()
        self.schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=self.SATURDAY,
            next_run_date=date(2026, 5, 16),
        )

    def _link(self, run_date: date, status: str) -> None:
        order = _make_template_order(self.tenant, self.customer)
        order.status = status
        order.save(update_fields=["status"])
        ScheduleOrderLink.objects.create(schedule=self.schedule, order=order, run_date=run_date)

    def test_lopende_afhaal_telt_mee(self) -> None:
        self._link(self.SATURDAY, "processing")

        self.assertEqual(len(klaarstaande_afhalen(self.schedule)), 1)

    def test_geannuleerde_afhaal_telt_niet_mee(self) -> None:
        self._link(self.SATURDAY, "cancelled")

        self.assertEqual(klaarstaande_afhalen(self.schedule), [])

    def test_mislukte_afhaal_telt_niet_mee(self) -> None:
        self._link(self.SATURDAY, "failed")

        self.assertEqual(klaarstaande_afhalen(self.schedule), [])

    def test_afhaal_van_voor_vandaag_telt_niet_mee(self) -> None:
        """Woensdag 6 mei is vandaag; zaterdag 2 mei is geleverd."""
        self._link(date(2026, 5, 2), "processing")

        self.assertEqual(klaarstaande_afhalen(self.schedule), [])

    def test_oplopend_op_datum(self) -> None:
        self._link(date(2026, 5, 16), "processing")
        self._link(self.SATURDAY, "processing")

        datums = [link.run_date for link in klaarstaande_afhalen(self.schedule)]

        self.assertEqual(datums, [self.SATURDAY, date(2026, 5, 16)])
