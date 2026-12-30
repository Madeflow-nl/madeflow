"""Tests voor de voorrangsregel: de dag-instelling wint van week en periode.

Een handmatige ``DailyCapacityOverride`` is praktijkwaarheid en overruled de
planning (week- en periodelimiet) op die ene dag. Zie
``docs/features/voorraadlimiet-per-periode.md``.

De deegpot is de enige uitzondering: die blijft naast de dag-instelling staan,
want de kilo's zijn het dak (beslissing 3, ``docs/features/deegcap-automatisch.md``).

Afgesplitst van test_services_availability.py (size-backstop ADR-0007); deelt de
order-helpers en de vaste datums met dat bestand.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import (
    DailyCapacityOverride,
    DoughPool,
    DoughPoolMember,
    PeriodCapacityLimit,
    Product,
)
from products.services.availability import (
    check_and_reserve,
    get_availability,
    get_bulk_availability,
)
from products.tests.test_services_availability import (
    DAY,
    WEEK_MON,
    WEEK_SUN,
    _OrderHelperMixin,
)


class DagInstellingWintTests(_OrderHelperMixin, MadeFlowTestCase):
    """Bestaat er een dag-instelling, dan gelden week en periode die dag niet."""

    def test_override_beats_week(self) -> None:
        """Dag-instelling 30 bij weekplan 11: de webshop laat er die dag 30 toe."""
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=11)
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=30, tenant=self.tenant
        )
        order = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(order, product, 9)

        self.assertEqual(get_availability(product, DAY, self.tenant), 30)

    def test_override_beats_period(self) -> None:
        """Periodelimiet volgt dezelfde regel als de week: de dag-instelling wint."""
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        PeriodCapacityLimit.objects.create(
            product=product,
            start_date=WEEK_MON,
            end_date=WEEK_SUN,
            capacity=8,
            tenant=self.tenant,
        )
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=25, tenant=self.tenant
        )
        order = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(order, product, 6)

        self.assertEqual(get_availability(product, DAY, self.tenant), 25)

    def test_override_beats_day_week_and_period_together(self) -> None:
        """Alle lagen gevuld: alleen de dag-instelling telt nog."""
        product = Product.objects.create(
            name="Stol", tenant=self.tenant, daily_capacity=5, weekly_capacity=11
        )
        PeriodCapacityLimit.objects.create(
            product=product,
            start_date=WEEK_MON,
            end_date=WEEK_SUN,
            capacity=8,
            tenant=self.tenant,
        )
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=30, tenant=self.tenant
        )
        order = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        self._make_line(order, product, 4)

        self.assertEqual(get_availability(product, DAY, self.tenant), 26)

    def test_lowering_override_wins(self) -> None:
        """Dag-instelling 3 bij weekplan 20: die dag maximaal 3, niet 20."""
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=20)
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=3, tenant=self.tenant
        )

        self.assertEqual(get_availability(product, DAY, self.tenant), 3)

    def test_override_zero_beats_room_in_the_week(self) -> None:
        """Nul is een aantal: uitverkocht die dag, ook al is de week nog leeg."""
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=20)
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=0, tenant=self.tenant
        )

        self.assertEqual(get_availability(product, DAY, self.tenant), 0)

    def test_override_only_applies_to_its_own_day(self) -> None:
        """De andere dagen van de week volgen gewoon de planning."""
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=11)
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=30, tenant=self.tenant
        )
        order = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(order, product, 4)

        # Maandag heeft geen dag-instelling: weekplan 11 min 4 besteld = 7.
        self.assertEqual(get_availability(product, WEEK_MON, self.tenant), 7)


class ZonderDagInstellingOngewijzigdTests(_OrderHelperMixin, MadeFlowTestCase):
    """Regressie: zonder dag-instelling verandert er niets aan het oude gedrag."""

    def test_week_still_binds_when_stricter(self) -> None:
        product = Product.objects.create(
            name="Stol", tenant=self.tenant, daily_capacity=20, weekly_capacity=11
        )
        order = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(order, product, 7)

        self.assertEqual(get_availability(product, DAY, self.tenant), 4)

    def test_period_still_binds_when_stricter(self) -> None:
        product = Product.objects.create(
            name="Stol", tenant=self.tenant, daily_capacity=20, weekly_capacity=50
        )
        PeriodCapacityLimit.objects.create(
            product=product,
            start_date=WEEK_MON,
            end_date=WEEK_SUN,
            capacity=8,
            tenant=self.tenant,
        )
        order = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(order, product, 6)

        self.assertEqual(get_availability(product, DAY, self.tenant), 2)

    def test_fixed_day_limit_still_binds_when_stricter(self) -> None:
        product = Product.objects.create(
            name="Stol", tenant=self.tenant, daily_capacity=5, weekly_capacity=50
        )

        self.assertEqual(get_availability(product, DAY, self.tenant), 5)


class BulkEnSinglePadStemmenOvereenTests(_OrderHelperMixin, MadeFlowTestCase):
    """De bulk-lijst (webshop) en het single-pad geven hetzelfde getal."""

    def test_both_paths_agree_on_an_override_day(self) -> None:
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=11)
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=30, tenant=self.tenant
        )
        order = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        self._make_line(order, product, 2)

        info = get_bulk_availability([product.pk], DAY, self.tenant)[product.pk]
        assert info is not None
        self.assertEqual(info.available, 28)
        self.assertEqual(info.binding_kind, "day")
        self.assertEqual(info.capacity, 30)
        self.assertEqual(get_availability(product, DAY, self.tenant), 28)

    def test_both_paths_agree_on_override_zero(self) -> None:
        """Override 0 in de bulk: uitverkocht, niet 'geen limiet'."""
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=20)
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=0, tenant=self.tenant
        )

        info = get_bulk_availability([product.pk], DAY, self.tenant)[product.pk]
        assert info is not None
        self.assertEqual(info.available, 0)
        self.assertTrue(info.is_sold_out)
        self.assertEqual(get_availability(product, DAY, self.tenant), 0)

    def test_variant_orders_count_on_the_override_day(self) -> None:
        """De dag-laag telt de varianten van de capacity_root mee."""
        parent = Product.objects.create(name="Desem", tenant=self.tenant, weekly_capacity=11)
        variant = Product.objects.create(name="Desem groot", tenant=self.tenant, parent=parent)
        DailyCapacityOverride.objects.create(
            product=parent, date=DAY, capacity=30, tenant=self.tenant
        )
        order = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        self._make_line(order, variant, 6)

        self.assertEqual(get_availability(variant, DAY, self.tenant), 24)


class CheckAndReserveVoorrangTests(_OrderHelperMixin, MadeFlowTestCase):
    """De race-veilige poort hanteert dezelfde voorrangsregel als de modal."""

    def test_reserve_allows_up_to_the_override_despite_week(self) -> None:
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=11)
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=30, tenant=self.tenant
        )

        self.assertEqual(check_and_reserve(product, DAY, self.tenant, 30), (True, 30))
        self.assertEqual(check_and_reserve(product, DAY, self.tenant, 31), (False, 30))

    def test_reserve_blocks_above_a_lowering_override(self) -> None:
        """Verlagende dag-instelling: de checkout laat er niet meer door dan de bakker zei."""
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=20)
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=3, tenant=self.tenant
        )

        self.assertEqual(check_and_reserve(product, DAY, self.tenant, 3), (True, 3))
        self.assertEqual(check_and_reserve(product, DAY, self.tenant, 4), (False, 3))

    def test_override_only_product_still_takes_the_lock_path(self) -> None:
        """Zonder vaste dag/week-limiet mag het snelpad de dag-cap niet weglekken."""
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=2, tenant=self.tenant
        )

        self.assertEqual(check_and_reserve(product, DAY, self.tenant, 3), (False, 2))


class VoorrangTenantIsolatieTests(_OrderHelperMixin, TwoTenantTestCase):
    """Een dag-instelling van een andere tenant bepaalt de voorrang niet."""

    def test_other_tenant_override_row_does_not_take_precedence(self) -> None:
        """Override-rij op dit product maar met een vreemde tenant: planning blijft gelden."""
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=11)
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=30, tenant=self.other_tenant
        )
        order = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(order, product, 7)

        self.assertEqual(get_availability(product, DAY, self.tenant), 4)
        info = get_bulk_availability([product.pk], DAY, self.tenant)[product.pk]
        assert info is not None
        self.assertEqual(info.binding_kind, "week")
        self.assertEqual(info.available, 4)

    def test_other_tenant_orders_do_not_eat_the_override(self) -> None:
        """Bestellingen van een andere tenant tellen niet af van de dag-instelling."""
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=10, tenant=self.tenant
        )
        order = self._make_order(self.other_tenant, self.other_customer, pickup_date=DAY)
        self._make_line(order, product, 8)

        self.assertEqual(get_availability(product, DAY, self.tenant), 10)


class CarveOutWeekTests(_OrderHelperMixin, MadeFlowTestCase):
    """Dagen met een eigen instelling tellen niet mee in de weekpot."""

    def test_extra_bake_day_does_not_drain_the_week(self) -> None:
        """Weekplan 11, maandag 7 gewoon, donderdag override 30 met 30 besteld.

        Zonder carve-out zou de weekpot leeg zijn en stond vrijdag onterecht op
        uitverkocht; met carve-out houdt vrijdag de 4 die er nog van het plan over is.
        """
        thursday = WEEK_MON + timedelta(days=3)
        friday = WEEK_MON + timedelta(days=4)
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=11)
        DailyCapacityOverride.objects.create(
            product=product, date=thursday, capacity=30, tenant=self.tenant
        )
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(o_mon, product, 7)
        o_thu = self._make_order(self.tenant, self.customer, pickup_date=thursday)
        self._make_line(o_thu, product, 30)

        self.assertEqual(get_availability(product, friday, self.tenant), 4)

    def test_lowering_override_frees_room_on_the_other_days(self) -> None:
        """Donderdag 3 bij weekplan 20: die 3 komen niet ten laste van de 20."""
        thursday = WEEK_MON + timedelta(days=3)
        friday = WEEK_MON + timedelta(days=4)
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=20)
        DailyCapacityOverride.objects.create(
            product=product, date=thursday, capacity=3, tenant=self.tenant
        )
        o_thu = self._make_order(self.tenant, self.customer, pickup_date=thursday)
        self._make_line(o_thu, product, 3)
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(o_mon, product, 5)

        self.assertEqual(get_availability(product, friday, self.tenant), 15)

    def test_delivery_order_on_an_override_day_is_also_carved_out(self) -> None:
        """Bezorg-orders tellen op delivery_date; de carve-out moet die net zo behandelen."""
        thursday = WEEK_MON + timedelta(days=3)
        friday = WEEK_MON + timedelta(days=4)
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=11)
        DailyCapacityOverride.objects.create(
            product=product, date=thursday, capacity=30, tenant=self.tenant
        )
        bezorg = self._make_delivery_order(self.tenant, self.customer, delivery_date=thursday)
        self._make_line(bezorg, product, 30)

        self.assertEqual(get_availability(product, friday, self.tenant), 11)

    def test_override_without_orders_does_not_go_negative(self) -> None:
        """Een override-dag zonder verkopen streept niets weg."""
        thursday = WEEK_MON + timedelta(days=3)
        friday = WEEK_MON + timedelta(days=4)
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=11)
        DailyCapacityOverride.objects.create(
            product=product, date=thursday, capacity=30, tenant=self.tenant
        )
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(o_mon, product, 7)

        self.assertEqual(get_availability(product, friday, self.tenant), 4)

    def test_override_outside_the_window_carves_nothing(self) -> None:
        """Een override in een andere week mag de telling van deze week niet raken."""
        next_week_thursday = WEEK_MON + timedelta(days=10)
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=11)
        DailyCapacityOverride.objects.create(
            product=product, date=next_week_thursday, capacity=30, tenant=self.tenant
        )
        o_next = self._make_order(self.tenant, self.customer, pickup_date=next_week_thursday)
        self._make_line(o_next, product, 30)
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(o_mon, product, 7)

        self.assertEqual(get_availability(product, DAY, self.tenant), 4)

    def test_two_products_do_not_share_their_carve_out(self) -> None:
        """Het ene product heeft een override, het andere niet: tellingen los."""
        thursday = WEEK_MON + timedelta(days=3)
        friday = WEEK_MON + timedelta(days=4)
        met = Product.objects.create(name="Met", tenant=self.tenant, weekly_capacity=11)
        zonder = Product.objects.create(name="Zonder", tenant=self.tenant, weekly_capacity=11)
        DailyCapacityOverride.objects.create(
            product=met, date=thursday, capacity=30, tenant=self.tenant
        )
        o_thu = self._make_order(self.tenant, self.customer, pickup_date=thursday)
        self._make_line(o_thu, met, 30)
        self._make_line(o_thu, zonder, 9)

        self.assertEqual(get_availability(met, friday, self.tenant), 11)
        self.assertEqual(get_availability(zonder, friday, self.tenant), 2)

    def test_bulk_and_single_agree_after_carve_out(self) -> None:
        """Property: de webshop-lijst en het single-pad geven hetzelfde getal."""
        thursday = WEEK_MON + timedelta(days=3)
        friday = WEEK_MON + timedelta(days=4)
        met = Product.objects.create(name="Met", tenant=self.tenant, weekly_capacity=11)
        zonder = Product.objects.create(name="Zonder", tenant=self.tenant, weekly_capacity=11)
        DailyCapacityOverride.objects.create(
            product=met, date=thursday, capacity=30, tenant=self.tenant
        )
        o_thu = self._make_order(self.tenant, self.customer, pickup_date=thursday)
        self._make_line(o_thu, met, 30)
        self._make_line(o_thu, zonder, 9)

        bulk = get_bulk_availability([met.pk, zonder.pk], friday, self.tenant)
        for product in (met, zonder):
            info = bulk[product.pk]
            assert info is not None
            self.assertEqual(info.available, get_availability(product, friday, self.tenant))


class CarveOutPeriodeTests(_OrderHelperMixin, MadeFlowTestCase):
    """De periodelimiet volgt dezelfde regel als de week (beslissing 1)."""

    def test_override_day_is_carved_out_of_the_period(self) -> None:
        thursday = WEEK_MON + timedelta(days=3)
        friday = WEEK_MON + timedelta(days=4)
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        PeriodCapacityLimit.objects.create(
            product=product,
            start_date=WEEK_MON,
            end_date=WEEK_SUN,
            capacity=10,
            tenant=self.tenant,
        )
        DailyCapacityOverride.objects.create(
            product=product, date=thursday, capacity=30, tenant=self.tenant
        )
        o_thu = self._make_order(self.tenant, self.customer, pickup_date=thursday)
        self._make_line(o_thu, product, 30)
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(o_mon, product, 6)

        self.assertEqual(get_availability(product, friday, self.tenant), 4)

    def test_bulk_period_carve_out_matches_single(self) -> None:
        thursday = WEEK_MON + timedelta(days=3)
        friday = WEEK_MON + timedelta(days=4)
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        PeriodCapacityLimit.objects.create(
            product=product,
            start_date=WEEK_MON,
            end_date=WEEK_SUN,
            capacity=10,
            tenant=self.tenant,
        )
        DailyCapacityOverride.objects.create(
            product=product, date=thursday, capacity=30, tenant=self.tenant
        )
        o_thu = self._make_order(self.tenant, self.customer, pickup_date=thursday)
        self._make_line(o_thu, product, 30)

        info = get_bulk_availability([product.pk], friday, self.tenant)[product.pk]
        assert info is not None
        self.assertEqual(info.available, 10)
        self.assertEqual(info.available, get_availability(product, friday, self.tenant))


class CarveOutTenantIsolatieTests(_OrderHelperMixin, TwoTenantTestCase):
    """Een override van een andere tenant streept niets weg."""

    def test_other_tenant_override_carves_nothing(self) -> None:
        thursday = WEEK_MON + timedelta(days=3)
        friday = WEEK_MON + timedelta(days=4)
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=11)
        DailyCapacityOverride.objects.create(
            product=product, date=thursday, capacity=30, tenant=self.other_tenant
        )
        o_thu = self._make_order(self.tenant, self.customer, pickup_date=thursday)
        self._make_line(o_thu, product, 7)

        # De vreemde override telt niet, dus donderdag blijft gewoon in de weekpot.
        self.assertEqual(get_availability(product, friday, self.tenant), 4)
        info = get_bulk_availability([product.pk], friday, self.tenant)[product.pk]
        assert info is not None
        self.assertEqual(info.available, 4)


def _pot_schema(kilos: str) -> dict[str, object]:
    """Woensdag bakt voor woensdag; DAY is een woensdag."""
    schema: dict[str, object] = {
        str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
    }
    schema["3"] = {"bakes": True, "kilos": kilos, "serves": [3]}
    return schema


class DeegpotBlijftNaastDeDagInstellingTests(_OrderHelperMixin, MadeFlowTestCase):
    """De enige laag die een dag-instelling overleeft.

    Zonder deze uitzondering schakelt een bakker die een losse dag bijstelt de
    pot ongemerkt uit en verkoopt hij meer dan er deeg is. Dat is de meest
    waarschijnlijke manier waarop de deegcap in productie stil zou falen, dus
    deze tests zijn niet optioneel.
    """

    def setUp(self) -> None:
        super().setUp()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.product = Product.objects.create(name="Desembrood", tenant=self.tenant)

    def _pot(self, kilos: str) -> DoughPool:
        pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=_pot_schema(kilos)
        )
        DoughPoolMember.objects.create(
            pool=pool,
            product=self.product,
            tenant=self.tenant,
            manual_dough_grams=Decimal("1000.00"),
        )
        return pool

    def test_pot_begrenst_een_ruimere_dag_instelling(self) -> None:
        """Dag-instelling 30, maar er past maar 10 brood aan deeg in: 10."""
        self._pot("10.000")
        DailyCapacityOverride.objects.create(
            product=self.product, date=DAY, capacity=30, tenant=self.tenant
        )
        self.assertEqual(get_availability(self.product, DAY, self.tenant), 10)

    def test_strengere_dag_instelling_wint_van_de_pot(self) -> None:
        """Andersom mag ook: een plafond eronder is strenger, en dat telt."""
        self._pot("40.000")
        DailyCapacityOverride.objects.create(
            product=self.product, date=DAY, capacity=5, tenant=self.tenant
        )
        self.assertEqual(get_availability(self.product, DAY, self.tenant), 5)

    def test_zonder_pot_verandert_er_niets(self) -> None:
        """De dag-instelling blijft in zijn eentje leidend."""
        DailyCapacityOverride.objects.create(
            product=self.product, date=DAY, capacity=30, tenant=self.tenant
        )
        self.assertEqual(get_availability(self.product, DAY, self.tenant), 30)

    def test_met_de_vlag_uit_verandert_er_niets(self) -> None:
        """Zelfde pot, vlag uit: de dag-instelling telt weer alleen."""
        self._pot("10.000")
        self.tenant.dough_pool_enabled = False
        self.tenant.save(update_fields=["dough_pool_enabled"])
        DailyCapacityOverride.objects.create(
            product=self.product, date=DAY, capacity=30, tenant=self.tenant
        )
        self.assertEqual(get_availability(self.product, DAY, self.tenant), 30)

    def test_week_en_periode_blijven_wel_vallen(self) -> None:
        """Ongewijzigd gedrag: alleen de pot is de uitzondering, niet de rest."""
        self._pot("40.000")
        self.product.weekly_capacity = 2
        self.product.save(update_fields=["weekly_capacity"])
        PeriodCapacityLimit.objects.create(
            product=self.product,
            start_date=WEEK_MON,
            end_date=WEEK_SUN,
            capacity=3,
            tenant=self.tenant,
        )
        DailyCapacityOverride.objects.create(
            product=self.product, date=DAY, capacity=30, tenant=self.tenant
        )
        # Week (2) en periode (3) vallen weg; pot (40) begrenst niet, dus 30.
        self.assertEqual(get_availability(self.product, DAY, self.tenant), 30)

    def test_verbruik_uit_de_pot_telt_ook_op_een_ingestelde_dag(self) -> None:
        """De pot loopt gewoon leeg, ook als er een dag-instelling boven staat."""
        self._pot("10.000")
        DailyCapacityOverride.objects.create(
            product=self.product, date=DAY, capacity=30, tenant=self.tenant
        )
        order = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        self._make_line(order, self.product, 4)
        self.assertEqual(get_availability(self.product, DAY, self.tenant), 6)
