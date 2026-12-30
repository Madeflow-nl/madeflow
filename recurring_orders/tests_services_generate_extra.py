"""Generator en stoppen met eenmalige extra's (COMMIT_3): één keer mee, daarna verbruikt."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from accounts.models import CustomerAccount
from core.models import ActivityLog
from core.models.audit_log import ActorType
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order
from products.models import Product, ProductPrice
from recurring_orders.models import OrderSchedule, ScheduleExtraLine
from recurring_orders.services import _build_idempotency_key, generate_due_order
from recurring_orders.services.create import pause_schedule, skip_next_run, stop_schedule
from recurring_orders.services.extra_lines import (
    add_extra_line,
    consume_extra_lines,
    open_extra_lines,
    regels_met_extras,
    remove_extra_lines_for_stop,
)
from recurring_orders.tests_closure_skip import (
    SVC_ENQUEUE,
    _make_pickup_location,
    _make_product,
    _make_schedule,
    _make_template_order,
)

TODAY = date(2026, 5, 6)
RUN_DATE = TODAY + timedelta(days=2)


@patch(SVC_ENQUEUE, MagicMock())
class _GenerateExtraBase(FrozenTimeMixin, MadeFlowTestCase):
    """Wekelijkse afspraak (2x Brood) met een open extra Croissant, klok bevroren."""

    def setUp(self) -> None:
        super().setUp()
        self.brood = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.croissant = Product.objects.create(
            tenant=self.tenant, name="Croissant", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.croissant, category=self.price_category, price=Decimal("2.00")
        )
        self.location = _make_pickup_location(self.tenant)
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        self.template_order = _make_template_order(
            self.tenant, self.customer, self.brood, self.location
        )
        self.schedule = _make_schedule(
            self.tenant, self.customer, self.template_order, next_run=RUN_DATE
        )

    def _add(self, product: Product, quantity: int = 1) -> ScheduleExtraLine:
        return add_extra_line(
            self.schedule, product, quantity, actor_user=self.user, actor_type=ActorType.CUSTOMER
        )

    def _activity(self, action: str) -> list[ActivityLog]:
        return list(
            ActivityLog.objects.for_tenant(self.tenant)
            .filter(action=action, target_id=self.schedule.pk)
            .order_by("id")
        )


class GeneratorNeemtExtraMeeTests(_GenerateExtraBase):
    def test_open_extra_wordt_orderregel_met_live_prijs(self) -> None:
        self._add(self.croissant, 3)

        order = generate_due_order(self.schedule)

        assert order is not None
        lines = {line.product_id: line for line in order.lines.all()}
        self.assertEqual(set(lines), {self.brood.pk, self.croissant.pk})
        self.assertEqual(lines[self.brood.pk].quantity, 2)
        self.assertEqual(lines[self.croissant.pk].quantity, 3)
        self.assertEqual(lines[self.croissant.pk].unit_price, Decimal("2.00"))

    def test_extra_is_daarna_verbruikt_met_order_en_log(self) -> None:
        extra = self._add(self.croissant)

        order = generate_due_order(self.schedule)

        extra.refresh_from_db()
        self.assertIsNotNone(extra.consumed_at)
        self.assertEqual(extra.consumed_order, order)
        self.assertFalse(open_extra_lines(self.schedule).exists())
        logs = self._activity("recurring_extra_consumed")
        self.assertEqual(len(logs), 1)
        assert order is not None
        self.assertEqual(logs[0].changes["order_number"], order.order_number)
        self.assertIsNone(logs[0].actor)

    def test_herhaalde_cron_run_maakt_geen_tweede_order(self) -> None:
        extra = self._add(self.croissant)
        first = generate_due_order(self.schedule)

        # Cron draait nog eens voor dezelfde afhaal (bv. na een herstart).
        self.schedule.next_run_date = RUN_DATE
        self.schedule.save(update_fields=["next_run_date"])
        second = generate_due_order(self.schedule)

        self.assertIsNone(second)
        self.assertEqual(
            Order.objects.for_tenant(self.tenant).exclude(pk=self.template_order.pk).count(), 1
        )
        extra.refresh_from_db()
        self.assertEqual(extra.consumed_order, first)
        self.assertEqual(len(self._activity("recurring_extra_consumed")), 1)

    def test_verbruikte_extra_gaat_niet_mee_in_de_run_erna(self) -> None:
        self._add(self.croissant)
        generate_due_order(self.schedule)

        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, RUN_DATE + timedelta(days=7))
        tweede = generate_due_order(self.schedule)

        assert tweede is not None
        self.assertEqual([line.product_id for line in tweede.lines.all()], [self.brood.pk])

    def test_twee_extras_van_verschillende_producten_gaan_allebei_mee(self) -> None:
        self._add(self.croissant, 2)
        self._add(self.brood, 1)

        order = generate_due_order(self.schedule)

        assert order is not None
        per_product = {line.product_id: line.quantity for line in order.lines.all()}
        # Brood: 2 uit de template plus 1 extra, samen op één regel (anders kan de klant
        # de bestelling in Mijn bestellingen niet meer wijzigen).
        self.assertEqual(order.lines.filter(product=self.brood).count(), 1)
        self.assertEqual(per_product[self.brood.pk], 3)
        self.assertEqual(per_product[self.croissant.pk], 2)
        self.assertEqual(
            ScheduleExtraLine.objects.for_tenant(self.tenant).filter(consumed_order=order).count(),
            2,
        )
        # Elke extra onthoudt de regel waar hij in zit.
        eigen = {
            extra.product_id: extra.consumed_order_line_id
            for extra in ScheduleExtraLine.objects.for_tenant(self.tenant).filter(
                consumed_order=order
            )
        }
        self.assertEqual(eigen[self.brood.pk], order.lines.get(product=self.brood).pk)
        self.assertEqual(eigen[self.croissant.pk], order.lines.get(product=self.croissant).pk)

    def test_klant_kan_de_bestelling_met_extra_nog_wijzigen(self) -> None:
        from orders.services.order_edit import OrderEditService

        self._add(self.brood, 1)
        order = generate_due_order(self.schedule)

        assert order is not None
        OrderEditService().update_order_lines_for_customer(
            order, [(self.brood.pk, 4)], actor_user=self.user, cutoff_exempt=True
        )
        self.assertEqual(order.lines.get(product=self.brood).quantity, 4)

    def test_idempotency_key_is_gelijk_met_en_zonder_extra(self) -> None:
        self._add(self.croissant)

        order = generate_due_order(self.schedule)

        assert order is not None
        self.assertEqual(
            str(order.idempotency_key), str(_build_idempotency_key(self.schedule.id, RUN_DATE))
        )

    def test_extra_van_ander_schedule_gaat_niet_mee(self) -> None:
        ander_template = _make_template_order(self.tenant, self.customer, self.brood, self.location)
        ander = _make_schedule(self.tenant, self.customer, ander_template, next_run=RUN_DATE)
        add_extra_line(
            ander, self.croissant, 5, actor_user=self.user, actor_type=ActorType.CUSTOMER
        )

        order = generate_due_order(self.schedule)

        assert order is not None
        self.assertEqual([line.product_id for line in order.lines.all()], [self.brood.pk])
        self.assertEqual(open_extra_lines(ander).count(), 1)

    def test_regels_met_extras_voegt_nieuw_product_toe(self) -> None:
        extra = self._add(self.croissant, 4)

        inputs = regels_met_extras([], [extra])

        self.assertEqual(len(inputs), 1)
        self.assertEqual(inputs[0].product_id, self.croissant.pk)
        self.assertEqual(inputs[0].quantity, 4)
        self.assertEqual(inputs[0].selected_option_ids, [])
        self.assertIsNone(inputs[0].custom_text)

    def test_regels_met_extras_telt_op_bij_de_vaste_regel(self) -> None:
        from orders.services.order_create import OrderLineInput

        vast = [OrderLineInput(product_id=self.brood.pk, quantity=2)]
        extra = self._add(self.brood, 1)

        inputs = regels_met_extras(vast, [extra])

        self.assertEqual([(i.product_id, i.quantity) for i in inputs], [(self.brood.pk, 3)])
        self.assertEqual(vast[0].quantity, 2)  # invoer blijft ongewijzigd

    def test_regels_met_extras_niet_bij_een_regel_met_eigen_tekst(self) -> None:
        from orders.services.order_create import OrderLineInput

        vast = [OrderLineInput(product_id=self.brood.pk, quantity=2, custom_text="Jarig")]
        extra = self._add(self.brood, 1)

        self.assertEqual(len(regels_met_extras(vast, [extra])), 2)

    def test_regels_met_extras_zonder_extras_is_gelijk(self) -> None:
        self.assertEqual(regels_met_extras([], []), [])

    def test_consume_slaat_al_verbruikte_rij_over(self) -> None:
        extra = self._add(self.croissant)
        order = generate_due_order(self.schedule)
        assert order is not None
        extra.refresh_from_db()

        self.assertEqual(consume_extra_lines(self.schedule, order, [extra]), 0)
        self.assertEqual(len(self._activity("recurring_extra_consumed")), 1)


class StoppenPauzerenOverslaanTests(_GenerateExtraBase):
    def test_stoppen_verwijdert_open_extras_en_logt(self) -> None:
        self._add(self.croissant, 2)

        stop_schedule(self.schedule, actor_user=self.user)

        self.assertFalse(ScheduleExtraLine.objects.for_tenant(self.tenant).exists())
        logs = self._activity("recurring_extra_removed")
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0].changes["reason"], "stopped")

    def test_stoppen_laat_verbruikte_extra_als_historiek_staan(self) -> None:
        extra = self._add(self.croissant)
        generate_due_order(self.schedule)

        self.assertEqual(remove_extra_lines_for_stop(self.schedule, self.user), 0)
        self.assertTrue(
            ScheduleExtraLine.objects.for_tenant(self.tenant).filter(pk=extra.pk).exists()
        )

    def test_pauzeren_laat_open_extra_staan(self) -> None:
        extra = self._add(self.croissant)

        pause_schedule(
            self.schedule,
            until_date=TODAY + timedelta(days=20),
            actor_user=self.user,
            actor_type=ActorType.CUSTOMER,
        )

        self.assertEqual(list(open_extra_lines(self.schedule)), [extra])

    def test_overslaan_laat_open_extra_staan_en_hij_gaat_mee_met_de_keer_erna(self) -> None:
        extra = self._add(self.croissant)

        skip_next_run(self.schedule, actor_user=self.user, actor_type=ActorType.CUSTOMER)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.volgende_levering, RUN_DATE + timedelta(days=7))
        # Sinds tripwire F is de overgeslagen dag een uitzondering: de eerste run stapt
        # eroverheen (geen order), de volgende run (elk kwartier) maakt de week erna.
        self.assertIsNone(generate_due_order(self.schedule))
        self.schedule.refresh_from_db()
        order = generate_due_order(self.schedule)

        assert order is not None
        self.assertEqual(order.pickup_date, RUN_DATE + timedelta(days=7))
        extra.refresh_from_db()
        self.assertEqual(extra.consumed_order, order)

    def test_gestopte_afspraak_bestaat_nog_als_orderschedule(self) -> None:
        """Stoppen is soft-delete: het schedule blijft, alleen de extra's zijn weg."""
        self._add(self.croissant)
        stop_schedule(self.schedule, actor_user=self.user)
        self.assertTrue(
            OrderSchedule.objects.for_tenant(self.tenant).filter(pk=self.schedule.pk).exists()
        )


class ExtraValtWegMaarBestellingGaatDoorTests(_GenerateExtraBase):
    """De vaste bestelling gaat voor: een extra die niet kan, blijft open staan."""

    def test_niet_leverbaar_product_sloopt_de_bestelling_niet(self) -> None:
        extra = self._add(self.croissant, 1)
        # Product wordt na het klaarzetten uit het seizoen gehaald.
        self.croissant.available_until = RUN_DATE - timedelta(days=1)
        self.croissant.save(update_fields=["available_until"])

        order = generate_due_order(self.schedule)

        assert order is not None
        self.assertEqual([line.product_id for line in order.lines.all()], [self.brood.pk])
        extra.refresh_from_db()
        self.assertIsNone(extra.consumed_at)
        self.assertEqual(list(open_extra_lines(self.schedule)), [extra])

    def test_volle_dagcap_laat_de_extra_vallen_niet_de_order(self) -> None:
        extra = self._add(self.croissant, 3)
        # Cap zakt na het klaarzetten tot onder wat template plus extra vraagt.
        self.croissant.daily_capacity = 1
        self.croissant.save(update_fields=["daily_capacity"])

        order = generate_due_order(self.schedule)

        assert order is not None
        self.assertEqual([line.product_id for line in order.lines.all()], [self.brood.pk])
        extra.refresh_from_db()
        self.assertIsNone(extra.consumed_at)

    def test_wat_wel_past_gaat_gewoon_mee(self) -> None:
        past_wel = self._add(self.croissant, 1)
        klapt = self._add(self.brood, 1)
        self.brood.daily_capacity = 2  # template vraagt er al 2
        self.brood.save(update_fields=["daily_capacity"])

        order = generate_due_order(self.schedule)

        assert order is not None
        per_product = [line.product_id for line in order.lines.all()]
        self.assertIn(self.croissant.pk, per_product)
        past_wel.refresh_from_db()
        klapt.refresh_from_db()
        self.assertIsNotNone(past_wel.consumed_at)
        self.assertIsNone(klapt.consumed_at)

    def test_een_extra_die_past_gaat_gewoon_mee(self) -> None:
        extra = self._add(self.croissant, 1)

        order = generate_due_order(self.schedule)

        assert order is not None
        extra.refresh_from_db()
        self.assertEqual(extra.consumed_order, order)


class CapaciteitslaagBuitenDeDagTests(_GenerateExtraBase):
    """Lagen buiten de dag-cap moeten net zo goed tot wegvallen leiden."""

    def test_weekcap_houdt_de_extra_tegen_en_niet_de_bestelling(self) -> None:
        """Alleen een week-limiet: de dag-check ziet die niet, create_order wel."""
        extra = self._add(self.croissant, 5)
        # Pas na het klaarzetten zet de bakker een weeklimiet; de dag-cap blijft leeg.
        self.croissant.weekly_capacity = 1
        self.croissant.save(update_fields=["weekly_capacity"])

        order = generate_due_order(self.schedule)

        assert order is not None
        self.assertEqual([line.product_id for line in order.lines.all()], [self.brood.pk])
        extra.refresh_from_db()
        self.assertIsNone(extra.consumed_at)

    def test_alleen_de_extra_die_knelt_valt_weg(self) -> None:
        """Twee extra's, een past er niet: de andere gaat gewoon mee."""
        past_wel = self._add(self.croissant, 1)
        knelt = self._add(self.brood, 5)
        self.brood.daily_capacity = 3  # template vraagt er al 2
        self.brood.save(update_fields=["daily_capacity"])

        order = generate_due_order(self.schedule)

        assert order is not None
        past_wel.refresh_from_db()
        knelt.refresh_from_db()
        self.assertEqual(past_wel.consumed_order, order)
        self.assertIsNone(knelt.consumed_at)


class BesteltijdGrensTests(_GenerateExtraBase):
    """Een product dat het aanmaakvenster nooit haalt, komt er niet in."""

    def test_besteltijd_langer_dan_het_venster_weigert_aan_de_deur(self) -> None:
        from recurring_orders.services.extra_lines import ProductNietLeverbaarError

        # De generator maakt de order recurring_order_advance_days (7) voor de afhaal.
        self.croissant.min_order_cutoff_days = 14
        self.croissant.save(update_fields=["min_order_cutoff_days"])

        with self.assertRaises(ProductNietLeverbaarError) as ctx:
            self._add(self.croissant, 1)

        self.assertIn("14 dagen besteltijd", str(ctx.exception))
        self.assertIn("7 dagen vooraf", str(ctx.exception))

    def test_besteltijd_binnen_het_venster_mag_wel(self) -> None:
        self.croissant.min_order_cutoff_days = 2
        self.croissant.save(update_fields=["min_order_cutoff_days"])

        extra = self._add(self.croissant, 1)

        self.assertEqual(extra.product, self.croissant)


class VerkenningLaatGeenSpoorNaTests(_GenerateExtraBase):
    """De kern van de opzet: mislukte pogingen mogen niets achterlaten."""

    def _tel(self) -> tuple[int, int]:
        from recurring_orders.models import ScheduleOrderLink

        return (
            Order.objects.for_tenant(self.tenant).count(),
            ScheduleOrderLink.objects.filter(schedule=self.schedule).count(),
        )

    def test_zoektocht_laat_geen_spookorder_of_dubbele_link_achter(self) -> None:
        """Bewust met een prijsfout, want dat is het pad dat deze opzet toevoegde."""
        past_wel = self._add(self.croissant, 1)
        kapot = self._add(self.brood, 1)
        ProductPrice.objects.filter(product=self.brood).delete()
        ProductPrice.objects.create(
            product=self.brood, category=self.price_category, price=Decimal("5.00")
        )
        # De extra-regel van brood valt weg op de prijs van zijn eigen regel niet,
        # maar op de dagcap; de template houdt zijn prijs, dus de order kan door.
        self.brood.daily_capacity = 2
        self.brood.save(update_fields=["daily_capacity"])
        self.assertIsNotNone(kapot.pk)
        orders_voor, links_voor = self._tel()

        order = generate_due_order(self.schedule)

        assert order is not None
        orders_na, links_na = self._tel()
        self.assertEqual(orders_na - orders_voor, 1)
        self.assertEqual(links_na - links_voor, 1)
        past_wel.refresh_from_db()
        self.assertEqual(past_wel.consumed_order, order)

    def test_product_zonder_prijs_sloopt_de_vaste_bestelling_niet(self) -> None:
        """Een prijsprobleem op een extra geeft een ValidationError, geen ValueError."""
        extra = self._add(self.croissant, 1)
        ProductPrice.objects.filter(product=self.croissant).delete()

        order = generate_due_order(self.schedule)

        assert order is not None
        self.assertEqual([line.product_id for line in order.lines.all()], [self.brood.pk])
        extra.refresh_from_db()
        self.assertIsNone(extra.consumed_at)


class ZoektochtGrensTests(_GenerateExtraBase):
    """De rem op de zoektocht laat de rest gewoon staan."""

    def test_extras_boven_de_grens_blijven_open_staan(self) -> None:
        from recurring_orders.services import generate as generate_module

        extras = []
        for nummer in range(3):
            product = Product.objects.create(
                tenant=self.tenant,
                name=f"Testbrood {nummer}",
                vat_category=self.vat_laag,
                is_active=True,
            )
            ProductPrice.objects.create(
                product=product, category=self.price_category, price=Decimal("1.00")
            )
            extras.append(self._add(product, 1))
        # De eerste extra knelt, zodat de poging met alles faalt en de zoektocht start.
        # De vaste regels blijven ongemoeid: die moeten hoe dan ook door.
        eerste_product = extras[0].product
        eerste_product.daily_capacity = 0
        eerste_product.save(update_fields=["daily_capacity"])

        with patch.object(generate_module, "MAX_EXTRAS_IN_ZOEKTOCHT", 1):
            order = generate_due_order(self.schedule)

        assert order is not None
        self.assertIn(self.brood.pk, [line.product_id for line in order.lines.all()])
        for extra in extras:
            extra.refresh_from_db()
            self.assertIsNone(
                extra.consumed_at,
                "de knellende extra en alles buiten de grens horen open te blijven",
            )
