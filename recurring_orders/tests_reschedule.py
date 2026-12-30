"""Tests voor het verzetten van de vaste dag van een herhaalafspraak.

Apart van `tests_template_edit.py` omdat dat bestand tegen de grootte-backstop
liep. Wat hier staat hoort bij elkaar: `update_next_run_date` en de vraag welke
klaarstaande bestelling met een nieuwe dag meeverhuist. Dat gedrag is in drie
reviewrondes zwaar bijgesteld; de klassenamen verwijzen naar de ronde die het
betreffende geval vond.
"""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal
from unittest.mock import patch

from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from core.models.audit_log import ActorType, AuditLog
from core.test_base import FrozenTimeMixin
from orders.models import Order
from orders.models.order_line import OrderLine
from recurring_orders.models import OrderSchedule, ScheduleOrderLink
from recurring_orders.services.template_edit import (
    DateNotBookableError,
    update_next_run_date,
)
from recurring_orders.tests_template_edit import _BaseTemplateEditTestCase


class RescheduleWithPendingOrderTests(FrozenTimeMixin, _BaseTemplateEditTestCase):
    """Het geval van een bakkerij, 5 sep 2026: de vaste dag verzetten binnen dezelfde week.

    De cron zet bestellingen dagen vooruit klaar, dus bij een lopende afspraak
    staat de afhaal van deze periode er al. Verzette de klant zijn dag, dan bleef
    die bestelling op de oude dag staan en kwam de nieuwe ernaast: twee
    leveringen in een week. Datums liggen vast via `FrozenTimeMixin` (woensdag
    6 mei 2026), want dit gedrag hangt volledig op weekdagen.
    """

    SATURDAY = date(2026, 5, 9)
    SUNDAY = date(2026, 5, 10)
    NEXT_SATURDAY = date(2026, 5, 16)
    NEXT_SUNDAY = date(2026, 5, 17)

    def setUp(self) -> None:
        super().setUp()
        self.schedule.start_date = self.SATURDAY
        self.schedule.next_run_date = self.NEXT_SATURDAY
        self.schedule.save(update_fields=["start_date", "next_run_date"])
        self.pending_order = self._generated_order(self.SATURDAY)
        self.link = ScheduleOrderLink.objects.create(
            schedule=self.schedule, order=self.pending_order, run_date=self.SATURDAY
        )

    def _generated_order(self, pickup: date, status: str = "processing") -> Order:
        """Een bestelling zoals de cron hem klaarzet, met dezelfde regels als de template."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=pickup,
            pickup_location=self.location,
            created_via="recurring_cron",
        )
        OrderLine.objects.create(
            order=order,
            product=self.product_a,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.41"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def test_pending_order_moves_along(self) -> None:
        """Zaterdag naar zondag: de klaarstaande bestelling verhuist mee."""
        outcome = update_next_run_date(self.schedule, new_date=self.SUNDAY, actor_user=self.user)

        self.pending_order.refresh_from_db()
        self.link.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertEqual(self.pending_order.pickup_date, self.SUNDAY)
        self.assertEqual(self.link.run_date, self.SUNDAY)
        assert outcome.moved_order is not None
        self.assertEqual(outcome.moved_order.pk, self.pending_order.pk)
        self.assertIsNone(outcome.stuck_order)

    def test_only_one_delivery_left_in_that_week(self) -> None:
        """De kern van de bug: na het verzetten staat er één afhaal in die week."""
        update_next_run_date(self.schedule, new_date=self.SUNDAY, actor_user=self.user)

        self.schedule.refresh_from_db()
        self.assertEqual(
            sorted(self.schedule.links.values_list("run_date", flat=True)), [self.SUNDAY]
        )
        # De afspraak wijst naar de week erna. Bleef hij op zondag 10 mei staan,
        # dan legde de cron er een tweede bestelling bovenop.
        self.assertEqual(self.schedule.next_run_date, self.NEXT_SUNDAY)

    def test_date_beyond_the_cycle_leaves_the_order_alone(self) -> None:
        """Zondag 17 mei ligt na de volgende geplande zaterdag, dus niets verhuist."""
        outcome = update_next_run_date(
            self.schedule, new_date=self.NEXT_SUNDAY, actor_user=self.user
        )

        self.pending_order.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertEqual(self.pending_order.pickup_date, self.SATURDAY)
        self.assertIsNone(outcome.moved_order)
        self.assertIsNone(outcome.stuck_order)
        self.assertEqual(self.schedule.next_run_date, self.NEXT_SUNDAY)

    def test_order_in_production_stays_put(self) -> None:
        """Een bestelling die niet meer te wijzigen is blijft op de oude dag staan."""
        self.pending_order.status = "completed"
        self.pending_order.save(update_fields=["status"])

        outcome = update_next_run_date(self.schedule, new_date=self.SUNDAY, actor_user=self.user)

        self.pending_order.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertEqual(self.pending_order.pickup_date, self.SATURDAY)
        self.assertIsNone(outcome.moved_order)
        assert outcome.stuck_order is not None
        self.assertEqual(outcome.stuck_order.pk, self.pending_order.pk)
        # De afspraak verzet wel: die week is geleverd, vanaf nu is het zondag.
        self.assertEqual(self.schedule.next_run_date, self.NEXT_SUNDAY)

    def test_without_pending_order_only_the_schedule_moves(self) -> None:
        """Staat er niets klaar, dan blijft het oude gedrag: alleen de afspraak schuift."""
        self.link.delete()

        outcome = update_next_run_date(self.schedule, new_date=self.SUNDAY, actor_user=self.user)

        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, self.SUNDAY)
        self.assertIsNone(outcome.moved_order)
        self.assertIsNone(outcome.stuck_order)

    def test_audit_keeps_the_day_the_customer_picked(self) -> None:
        """De afspraak komt een week later uit; de keuze van de klant blijft leesbaar."""
        update_next_run_date(
            self.schedule,
            new_date=self.SUNDAY,
            actor_user=self.user,
            actor_type=ActorType.CUSTOMER,
        )

        ct = ContentType.objects.get_for_model(OrderSchedule)
        log = AuditLog.objects.filter(
            tenant=self.tenant,
            target_content_type=ct,
            target_id=self.schedule.pk,
            action="next_run_date_changed",
        ).first()
        assert log is not None
        self.assertEqual(log.field_changes["next_run_date"]["new"], self.NEXT_SUNDAY.isoformat())
        self.assertEqual(log.field_changes["requested_date"], self.SUNDAY.isoformat())

    def test_specific_weekdays_follows_the_rhythm_not_seven_days(self) -> None:
        """Bij wo plus za is de volgende geplande afhaal woensdag, geen week later."""
        wednesday = date(2026, 5, 13)
        self.schedule.frequency = "specific_weekdays"
        self.schedule.weekday_mask = [2, 5]
        self.schedule.next_run_date = wednesday
        self.schedule.save(update_fields=["frequency", "weekday_mask", "next_run_date"])

        outcome = update_next_run_date(self.schedule, new_date=self.SUNDAY, actor_user=self.user)

        self.pending_order.refresh_from_db()
        self.schedule.refresh_from_db()
        # Zondag 10 mei ligt tussen zaterdag 9 en woensdag 13: dezelfde periode.
        self.assertIsNotNone(outcome.moved_order)
        self.assertEqual(self.pending_order.pickup_date, self.SUNDAY)
        self.assertEqual(self.schedule.next_run_date, wednesday)

    def test_own_pending_order_does_not_fill_the_day(self) -> None:
        """De eigen klaarstaande bestelling mag de gekozen dag niet volmelden."""
        self.link.run_date = self.SUNDAY
        self.link.save(update_fields=["run_date"])
        self.pending_order.pickup_date = self.SUNDAY
        self.pending_order.save(update_fields=["pickup_date"])
        self.product_a.daily_capacity = 2
        self.product_a.save(update_fields=["daily_capacity"])

        outcome = update_next_run_date(self.schedule, new_date=self.SUNDAY, actor_user=self.user)

        self.schedule.refresh_from_db()
        self.assertIsNone(outcome.moved_order)
        self.assertIsNone(outcome.stuck_order)
        self.assertEqual(self.schedule.next_run_date, self.NEXT_SUNDAY)


class RescheduleKoudeBlikTests(FrozenTimeMixin, _BaseTemplateEditTestCase):
    """De gaten die een koude blik op de eerste versie van deze fix vond.

    Elk van deze gevallen stond na de eerste ronde nog open en is met echte
    prod-data bevestigd: vijf afspraken hadden op dat moment twee klaarstaande
    afhalen, en er stond een geannuleerde bestelling met een toekomstige link.
    """

    SATURDAY = date(2026, 5, 9)
    SUNDAY = date(2026, 5, 10)
    NEXT_SATURDAY = date(2026, 5, 16)
    NEXT_SUNDAY = date(2026, 5, 17)
    THIRD_SUNDAY = date(2026, 5, 24)

    def setUp(self) -> None:
        super().setUp()
        self.schedule.start_date = self.SATURDAY
        self.schedule.next_run_date = self.NEXT_SATURDAY
        self.schedule.save(update_fields=["start_date", "next_run_date"])

    def _order(self, pickup: date, status: str = "processing") -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=pickup,
            pickup_location=self.location,
            created_via="recurring_cron",
        )
        OrderLine.objects.create(
            order=order,
            product=self.product_a,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.41"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def _link(self, run_date: date, status: str = "processing") -> ScheduleOrderLink:
        return ScheduleOrderLink.objects.create(
            schedule=self.schedule, order=self._order(run_date, status), run_date=run_date
        )

    def test_geannuleerde_afhaal_blokkeert_het_verzetten_niet(self) -> None:
        """Een door een sluiting geannuleerde bestelling is geen levering."""
        self._link(self.SATURDAY, status="cancelled")

        outcome = update_next_run_date(self.schedule, new_date=self.SUNDAY, actor_user=self.user)

        self.schedule.refresh_from_db()
        self.assertIsNone(outcome.stuck_order)
        self.assertIsNone(outcome.moved_order)
        # De afspraak gaat gewoon naar de gekozen dag: er staat niets klaar.
        self.assertEqual(self.schedule.next_run_date, self.SUNDAY)

    def test_tweede_klaarstaande_afhaal_levert_geen_extra_bestelling(self) -> None:
        """Met twee bestellingen klaar mag de afspraak niet naast de tweede landen.

        Maatstaf is of er een levering BIJ komt, niet of twee bestaande dicht op
        elkaar staan. Hier stonden er al twee (za 9 en za 16 mei); na het verzetten
        naar zondag staan dezelfde twee er nog (zo 10 en za 16). De afspraak zelf
        moet dan voorbij 16 mei: de eerste vrije zondag is 24 mei, want 17 mei zou
        er een derde bestelling naast die van 16 mei leggen.
        """
        self._link(self.SATURDAY)
        self._link(self.NEXT_SATURDAY)

        update_next_run_date(self.schedule, new_date=self.SUNDAY, actor_user=self.user)

        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, self.THIRD_SUNDAY)
        run_dates = sorted(self.schedule.links.values_list("run_date", flat=True))
        self.assertEqual(run_dates, [self.SUNDAY, self.NEXT_SATURDAY])

    def test_datum_voorbij_de_besteltijd_wordt_geweigerd(self) -> None:
        """Het gewone wijzigpad weigert zo'n dag; dit pad hoort dat ook te doen."""
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 2
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])
        self._link(self.SATURDAY)

        # Vandaag is woensdag 6 mei; donderdag 7 mei valt binnen de besteltermijn.
        with self.assertRaises(DateNotBookableError):
            update_next_run_date(self.schedule, new_date=date(2026, 5, 7), actor_user=self.user)

    def test_mail_gaat_pas_na_commit(self) -> None:
        """Binnen de transactie mailen laat bij een rollback een onjuiste mail achter."""
        self._link(self.SATURDAY)

        with patch("recurring_orders.services.template_edit._mail_verhuisde_bestelling") as mailer:
            with patch("django.db.transaction.on_commit") as on_commit:
                update_next_run_date(self.schedule, new_date=self.SUNDAY, actor_user=self.user)

        mailer.assert_not_called()
        self.assertTrue(
            any(
                "_mail_verhuisde_bestelling" in str(c) or callable(c.args[0])
                for c in on_commit.mock_calls
            ),
            "de mail hoort via transaction.on_commit te lopen",
        )


class RescheduleTweedeKoudeBlikTests(FrozenTimeMixin, _BaseTemplateEditTestCase):
    """Gaten die een tweede koude blik in de reparaties zelf vond.

    De les uit deze ronde: een reparatie kan de oorspronkelijke fout half dichten.
    De eerste ronde liet de meeverhuizende bestelling niet meer als bezet tellen,
    ook wanneer hij helemaal niet verhuisde.
    """

    SATURDAY = date(2026, 5, 9)
    SUNDAY = date(2026, 5, 10)
    NEXT_SUNDAY = date(2026, 5, 17)

    def setUp(self) -> None:
        super().setUp()
        self.schedule.start_date = self.SATURDAY
        self.schedule.next_run_date = date(2026, 5, 16)
        self.schedule.save(update_fields=["start_date", "next_run_date"])

    def _order(self, pickup: date, status: str = "processing") -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=pickup,
            pickup_location=self.location,
            created_via="recurring_cron",
        )
        OrderLine.objects.create(
            order=order,
            product=self.product_a,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.41"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def test_vastzittende_bestelling_blijft_de_dag_bezetten(self) -> None:
        """Wat blijft staan bezet zijn dag, dus de afspraak moet eromheen.

        De reparatie van ronde een sloot de meeverhuizende bestelling uit als
        bezetting. Lukte die verhuizing niet, dan landde de afspraak er alsnog
        naast: precies de dubbele week van za plus zo die de fix moest sluiten.
        """
        order = self._order(self.SATURDAY, status="completed")  # zit in de bakkerij
        ScheduleOrderLink.objects.create(
            schedule=self.schedule, order=order, run_date=self.SATURDAY
        )

        # Donderdag 7 mei ligt VOOR de vastzittende bestelling van zaterdag 9 mei.
        # De week erna valt dan op 14 mei, en dat is vijf dagen na 9 mei: nog altijd
        # dezelfde periode. Kies je de dag erna, zoals zondag, dan ligt de volgende
        # keer vanzelf al voorbij 9 mei en dekt de test het gat niet af.
        thursday = date(2026, 5, 7)
        outcome = update_next_run_date(self.schedule, new_date=thursday, actor_user=self.user)

        self.schedule.refresh_from_db()
        self.assertIsNotNone(outcome.stuck_order)
        order.refresh_from_db()
        self.assertEqual(order.pickup_date, self.SATURDAY)
        # Donderdag 14 mei: het ritme dat de klant vroeg, ingaand vanaf zijn keuze.
        # Vijf dagen na de bestelling die bleef staan is krap, maar er komt geen
        # levering bij: hij had 9 en 16 mei, hij krijgt 9 en 14 mei. Een hele
        # ritme-stap eisen zou hem juist een week kosten, en dat is precies wat
        # een maandelijkse klant een maand kostte.
        self.assertEqual(self.schedule.next_run_date, date(2026, 5, 14))

    def test_bezorgafspraak_houdt_zijn_oude_datum_in_de_mail(self) -> None:
        """Bij bezorgen staat de datum in delivery_date, niet in pickup_date."""
        template = self.template
        assert template is not None
        template.fulfilment_type = "delivery"
        template.pickup_location = None
        template.save(update_fields=["fulfilment_type", "pickup_location"])
        order = self._order(self.SATURDAY)
        order.fulfilment_type = "delivery"
        order.delivery_date = self.SATURDAY
        order.pickup_date = None
        order.save(update_fields=["fulfilment_type", "delivery_date", "pickup_date"])
        ScheduleOrderLink.objects.create(
            schedule=self.schedule, order=order, run_date=self.SATURDAY
        )

        outcome = update_next_run_date(self.schedule, new_date=self.SUNDAY, actor_user=self.user)

        assert outcome.moved_order is not None
        outcome.moved_order.refresh_from_db()
        # De bezorgdatum is verhuisd, en `fulfilment_date` levert hem terug zodat
        # zowel de mail als de bevestiging een datum kunnen noemen.
        self.assertEqual(outcome.moved_order.fulfilment_date, self.SUNDAY)

    def test_ritmewijziging_landt_niet_naast_een_klaarstaande_bestelling(self) -> None:
        """`update_frequency` herberekent vanaf vandaag en kende die grens niet."""
        from recurring_orders.services.template_edit import update_frequency

        # Woensdag 6 mei is vandaag; de bestelling van donderdag 7 mei staat klaar.
        thursday = date(2026, 5, 7)
        order = self._order(thursday)
        ScheduleOrderLink.objects.create(schedule=self.schedule, order=order, run_date=thursday)

        update_frequency(
            self.schedule,
            new_frequency="specific_weekdays",
            new_weekday_mask=[3, 6],  # donderdag en zondag
            new_interval_days=None,
            actor_user=self.user,
        )

        self.schedule.refresh_from_db()
        # Donderdag 7 mei is bezet, dus de eerstvolgende vrije mask-dag is zondag 10 mei.
        self.assertEqual(self.schedule.next_run_date, self.SUNDAY)


class RescheduleAfstandsmodelTests(FrozenTimeMixin, _BaseTemplateEditTestCase):
    """De gevallen waarop het oude periode-model stukliep.

    Dat model ankerde een ritme-periode op de vroegste van twee datums, en dat
    klopt alleen als die datum op het ritme-raster ligt. Het afstandsmodel kent
    dat onderscheid niet: de klant verzet de levering die het dichtst bij zijn
    keuze ligt.
    """

    def _order(self, pickup: date, status: str = "processing") -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=pickup,
            pickup_location=self.location,
            created_via="recurring_cron",
        )
        OrderLine.objects.create(
            order=order,
            product=self.product_a,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.41"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def _link(self, run_date: date, status: str = "processing") -> ScheduleOrderLink:
        return ScheduleOrderLink.objects.create(
            schedule=self.schedule, order=self._order(run_date, status), run_date=run_date
        )

    def test_eerdere_dag_bij_afspraak_op_alleen_zaterdag(self) -> None:
        """Het gat waarop ronde drie viel: de bestelling werd niet eens gevonden.

        Mask alleen zaterdag, bestelling klaar voor za 9 mei, klant kiest do 7 mei.
        Het periode-model rekende de periode vanaf donderdag tot de eerstvolgende
        zaterdag, kwam uit op 9 mei zelf, en zag geen botsing. De bestelling bleef
        staan en de cron legde er een tweede naast.
        """
        self.schedule.frequency = "specific_weekdays"
        self.schedule.weekday_mask = [5]
        self.schedule.start_date = date(2026, 5, 9)
        self.schedule.next_run_date = date(2026, 5, 16)
        self.schedule.save(
            update_fields=["frequency", "weekday_mask", "start_date", "next_run_date"]
        )
        link = self._link(date(2026, 5, 9))

        outcome = update_next_run_date(
            self.schedule, new_date=date(2026, 5, 7), actor_user=self.user
        )

        link.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertIsNotNone(outcome.moved_order)
        self.assertEqual(link.run_date, date(2026, 5, 7))
        # De volgende zaterdag is 9 mei, maar die ligt twee dagen na de verzette
        # levering; 16 mei is de eerste die genoeg ruimte laat.
        self.assertEqual(self.schedule.next_run_date, date(2026, 5, 16))

    def test_maandelijks_laat_de_bestelling_van_vorige_maand_staan(self) -> None:
        """Het periode-model verhuisde hier een bestelling die had moeten blijven."""
        self.schedule.frequency = "monthly"
        self.schedule.weekday_mask = []
        self.schedule.start_date = date(2026, 5, 9)
        self.schedule.next_run_date = date(2026, 6, 9)
        self.schedule.save(
            update_fields=["frequency", "weekday_mask", "start_date", "next_run_date"]
        )
        link = self._link(date(2026, 5, 9))

        outcome = update_next_run_date(
            self.schedule, new_date=date(2026, 6, 6), actor_user=self.user
        )

        link.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertIsNone(outcome.moved_order)
        self.assertEqual(link.run_date, date(2026, 5, 9))
        # De keuze van de klant telt: geen maand overslaan.
        self.assertEqual(self.schedule.next_run_date, date(2026, 6, 6))

    def test_ritmewijziging_slaat_geen_periode_over(self) -> None:
        """Wekelijks naar maandelijks mag de klant geen maand kosten."""
        from recurring_orders.services.template_edit import update_frequency

        self.schedule.start_date = date(2026, 5, 9)
        self.schedule.next_run_date = date(2026, 5, 16)
        self.schedule.save(update_fields=["start_date", "next_run_date"])
        self._link(date(2026, 5, 9))

        update_frequency(
            self.schedule,
            new_frequency="monthly",
            new_weekday_mask=[],
            new_interval_days=None,
            actor_user=self.user,
        )

        self.schedule.refresh_from_db()
        # Keuze 1a (3 okt): het nieuwe ritme begint na de bestelling van 9 mei die
        # al klaarstaat, dus een maand daarna: 9 juni. Het oude model duwde de
        # eerste maandelijkse keer weg naar juli.
        self.assertEqual(self.schedule.next_run_date, date(2026, 6, 9))


class RescheduleVierdeKoudeBlikTests(FrozenTimeMixin, _BaseTemplateEditTestCase):
    """Waar het afstandsmodel nog een levering liet verdwijnen.

    `_eerste_vrije_run` mat de ruimte naar voren en de afstand naar achteren. Bij
    een ritme met ongelijke stappen kantelt dat: een kandidaat die precies op het
    ritme lag werd als botsing weggegooid.
    """

    def _order(self, pickup: date) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=pickup,
            pickup_location=self.location,
            created_via="recurring_cron",
        )
        OrderLine.objects.create(
            order=order,
            product=self.product_a,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.41"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def _link(self, run_date: date) -> ScheduleOrderLink:
        return ScheduleOrderLink.objects.create(
            schedule=self.schedule, order=self._order(run_date), run_date=run_date
        )

    def test_maandelijks_verliest_geen_maand_bij_een_verhuizing(self) -> None:
        """Een dag opschuiven mag de levering van de maand erna niet opeten.

        De maand na de kandidaat is soms een dag langer dan die ervoor. Met een
        hele ritme-stap als maat viel 11 juli daardoor weg tegen een bestelling
        van 11 juni, en schoof de afspraak door naar augustus.
        """
        self.schedule.frequency = "monthly"
        self.schedule.weekday_mask = []
        self.schedule.start_date = date(2026, 6, 10)
        self.schedule.next_run_date = date(2026, 7, 10)
        self.schedule.save(
            update_fields=["frequency", "weekday_mask", "start_date", "next_run_date"]
        )
        link = self._link(date(2026, 6, 10))

        outcome = update_next_run_date(
            self.schedule, new_date=date(2026, 6, 11), actor_user=self.user
        )

        link.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertIsNotNone(outcome.moved_order)
        self.assertEqual(link.run_date, date(2026, 6, 11))
        self.assertEqual(self.schedule.next_run_date, date(2026, 7, 11))

    def test_vaste_weekdag_verliest_geen_week_na_een_dag_opschuiven(self) -> None:
        """Elke maandag, een keer naar dinsdag: de week erna blijft maandag.

        Zes dagen later is bij een weekritme gewoon de volgende keer. Met een hele
        stap als maat schoof hij door naar de maandag daarna en miste de klant een
        week, terwijl dezelfde afspraak als `weekly` dat niet deed.
        """
        self.schedule.frequency = "specific_weekdays"
        self.schedule.weekday_mask = [0]
        self.schedule.start_date = date(2026, 5, 11)
        self.schedule.next_run_date = date(2026, 5, 18)
        self.schedule.save(
            update_fields=["frequency", "weekday_mask", "start_date", "next_run_date"]
        )
        self._link(date(2026, 5, 11))

        update_next_run_date(self.schedule, new_date=date(2026, 5, 12), actor_user=self.user)

        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, date(2026, 5, 18))

    def test_twee_dagen_ertussen_blijft_wel_te_dicht(self) -> None:
        """De soepelere maat mag de echte dubbele levering niet doorlaten."""
        self.schedule.frequency = "specific_weekdays"
        self.schedule.weekday_mask = [5]
        self.schedule.start_date = date(2026, 5, 9)
        self.schedule.next_run_date = date(2026, 5, 16)
        self.schedule.save(
            update_fields=["frequency", "weekday_mask", "start_date", "next_run_date"]
        )
        self._link(date(2026, 5, 9))

        update_next_run_date(self.schedule, new_date=date(2026, 5, 7), actor_user=self.user)

        self.schedule.refresh_from_db()
        # Zaterdag 9 mei ligt twee dagen na de verzette levering van donderdag.
        self.assertEqual(self.schedule.next_run_date, date(2026, 5, 16))


class RescheduleVijfdeKoudeBlikTests(FrozenTimeMixin, _BaseTemplateEditTestCase):
    """De dag die een verhuisde bestelling verliet is verbruikt, niet vrij.

    De bestelling neemt zijn idempotency-sleutel mee, en die is op de oude dag
    gebouwd (`recurring-<schedule>-<datum>`, met een unique constraint). Landt de
    afspraak er alsnog op, dan botst de cron elke run op die sleutel zonder zijn
    datum te verhogen. Via het incassopad, dat een andere sleutel gebruikt, komt
    er juist wel een tweede bestelling met een tweede incasso.
    """

    def _order(self, pickup: date) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=pickup,
            pickup_location=self.location,
            created_via="recurring_cron",
        )
        OrderLine.objects.create(
            order=order,
            product=self.product_a,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.41"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def _link(self, run_date: date) -> ScheduleOrderLink:
        return ScheduleOrderLink.objects.create(
            schedule=self.schedule, order=self._order(run_date), run_date=run_date
        )

    def test_afspraak_landt_niet_op_de_dag_die_de_bestelling_verliet(self) -> None:
        """Maandag, woensdag, vrijdag; een bestelling schuift van maandag naar zondag.

        De volgende maandag is dan de dag die de bestelling zojuist verliet. Daar
        ligt nog de sleutel van die bestelling, dus de afspraak moet eroverheen.
        """
        self.schedule.frequency = "specific_weekdays"
        self.schedule.weekday_mask = [0, 2, 4]
        self.schedule.start_date = date(2026, 5, 6)
        self.schedule.next_run_date = date(2026, 5, 15)
        self.schedule.save(
            update_fields=["frequency", "weekday_mask", "start_date", "next_run_date"]
        )
        for dag in (date(2026, 5, 6), date(2026, 5, 8), date(2026, 5, 11), date(2026, 5, 13)):
            self._link(dag)

        outcome = update_next_run_date(
            self.schedule, new_date=date(2026, 5, 10), actor_user=self.user
        )

        self.schedule.refresh_from_db()
        self.assertIsNotNone(outcome.moved_order)
        self.assertNotEqual(self.schedule.next_run_date, date(2026, 5, 11))
        self.assertGreater(self.schedule.next_run_date, date(2026, 5, 11))

    def test_de_verhuisde_bestelling_houdt_zijn_eigen_dag(self) -> None:
        """De verhuizing zelf moet gewoon lukken; de guard mag hem niet blokkeren."""
        self.schedule.start_date = date(2026, 5, 9)
        self.schedule.next_run_date = date(2026, 5, 16)
        self.schedule.save(update_fields=["start_date", "next_run_date"])
        link = self._link(date(2026, 5, 9))

        update_next_run_date(self.schedule, new_date=date(2026, 5, 10), actor_user=self.user)

        link.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertEqual(link.run_date, date(2026, 5, 10))
        self.assertEqual(self.schedule.next_run_date, date(2026, 5, 17))
