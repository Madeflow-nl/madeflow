"""Tests voor get_capacity_breakdown en set_daily_capacity_override.

Afgesplitst uit test_services_availability.py (size-backstop ADR-0007);
deelt de order-helpers en vaste datums met dat bestand.
"""

from __future__ import annotations

from datetime import date, timedelta

from core.models import ActivityLog
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import DailyCapacityOverride, PeriodCapacityLimit, Product
from products.services.availability import (
    CapacityBreakdown,
    CapacityLayerInfo,
    get_availability,
    get_capacity_breakdown,
)
from products.services.capacity_override import set_daily_capacity_override
from products.tests.test_services_availability import (
    DAY,
    WEEK_MON,
    WEEK_SUN,
    _OrderHelperMixin,
)
from products.tests.test_services_prepared_layer import DONDERDAG
from products.tests.test_services_prepared_layer import _Base as _PreparedBase


class CapacityBreakdownTests(_OrderHelperMixin, MadeFlowTestCase):
    """get_capacity_breakdown toont alle lagen met binding conform de engine."""

    def _layer(self, breakdown: CapacityBreakdown, kind: str) -> CapacityLayerInfo:
        return next(layer for layer in breakdown.layers if layer.kind == kind)

    def test_rozijnenbrood_override_plus_weekcap(self) -> None:
        """Dag-instelling 15 wint van weekplan 11: override bindt, effectief 11.

        De week-rij blijft zichtbaar maar bindt niet meer, en haar telling laat de
        override-dag weg: van de 7 die er die week besteld zijn horen er 4 bij
        woensdag (de override-dag), dus de week telt er nog 3. Het werkelijke
        weektotaal komt er in COMMIT_4 als apart getal naast.
        """
        product = Product.objects.create(
            name="Rozijnenbrood", tenant=self.tenant, weekly_capacity=11
        )
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=15, tenant=self.tenant
        )
        o_day = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        self._make_line(o_day, product, 4)
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(o_mon, product, 3)

        breakdown = get_capacity_breakdown(product, DAY, self.tenant)

        day_fixed = self._layer(breakdown, "day_fixed")
        self.assertIsNone(day_fixed.capacity)
        self.assertFalse(day_fixed.binding)
        day_override = self._layer(breakdown, "day_override")
        self.assertEqual(day_override.capacity, 15)
        self.assertEqual(day_override.ordered, 4)
        self.assertEqual(day_override.available, 11)
        self.assertTrue(day_override.binding)
        week = self._layer(breakdown, "week")
        self.assertEqual(week.capacity, 11)
        self.assertEqual(week.ordered, 3)
        self.assertEqual(week.available, 8)
        self.assertFalse(week.binding)
        self.assertEqual((week.window_start, week.window_end), (WEEK_MON, WEEK_SUN))
        self.assertEqual(breakdown.effective_available, 11)
        self.assertEqual(breakdown.effective_available, get_availability(product, DAY, self.tenant))

    def test_only_fixed_day_cap(self) -> None:
        """Alleen daily_capacity: day_fixed bindt, override-rij aanwezig zonder cap."""
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=20)
        order = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        self._make_line(order, product, 6)

        breakdown = get_capacity_breakdown(product, DAY, self.tenant)

        day_fixed = self._layer(breakdown, "day_fixed")
        self.assertEqual(day_fixed.capacity, 20)
        self.assertEqual(day_fixed.available, 14)
        self.assertTrue(day_fixed.binding)
        day_override = self._layer(breakdown, "day_override")
        self.assertIsNone(day_override.capacity)
        self.assertIsNone(day_override.available)
        self.assertFalse(day_override.binding)
        self.assertEqual(breakdown.effective_available, 14)

    def test_override_wins_binding_from_fixed(self) -> None:
        """Vaste daglimiet én override: binding op de override-rij (engine-gedrag)."""
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=20)
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=5, tenant=self.tenant
        )
        breakdown = get_capacity_breakdown(product, DAY, self.tenant)
        self.assertFalse(self._layer(breakdown, "day_fixed").binding)
        self.assertTrue(self._layer(breakdown, "day_override").binding)
        self.assertEqual(breakdown.effective_available, 5)
        self.assertEqual(breakdown.effective_available, get_availability(product, DAY, self.tenant))

    def test_override_zero_is_sold_out(self) -> None:
        """Nul is een aantal: override 0 komt door als 0, niet als None."""
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=0, tenant=self.tenant
        )
        breakdown = get_capacity_breakdown(product, DAY, self.tenant)
        day_override = self._layer(breakdown, "day_override")
        self.assertEqual(day_override.capacity, 0)
        self.assertEqual(day_override.available, 0)
        self.assertTrue(day_override.binding)
        self.assertEqual(breakdown.effective_available, 0)

    def test_no_caps_all_rows_present_effective_none(self) -> None:
        """Geen enkele cap: drie vaste rijen met capacity None, effective None."""
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        breakdown = get_capacity_breakdown(product, DAY, self.tenant)
        self.assertEqual(
            [layer.kind for layer in breakdown.layers], ["day_fixed", "day_override", "week"]
        )
        for layer in breakdown.layers:
            self.assertIsNone(layer.capacity)
            self.assertIsNone(layer.available)
            self.assertFalse(layer.binding)
        self.assertIsNone(breakdown.effective_available)
        self.assertIsNone(get_availability(product, DAY, self.tenant))

    def test_period_layer_carries_period_id(self) -> None:
        """Periode-rijen dragen hun PK mee (bewerk-pad merget op id)."""
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        limit = PeriodCapacityLimit.objects.create(
            product=product,
            start_date=WEEK_MON,
            end_date=WEEK_SUN,
            capacity=8,
            tenant=self.tenant,
        )
        breakdown = get_capacity_breakdown(product, DAY, self.tenant)
        period = self._layer(breakdown, "period")
        self.assertEqual(period.period_id, limit.pk)
        self.assertIsNone(self._layer(breakdown, "day_fixed").period_id)

    def test_period_only_when_covering(self) -> None:
        """Alleen periodes die de datum dekken krijgen een rij."""
        product = Product.objects.create(name="Stol", tenant=self.tenant)
        PeriodCapacityLimit.objects.create(
            product=product,
            start_date=WEEK_MON,
            end_date=WEEK_SUN,
            capacity=8,
            tenant=self.tenant,
        )
        PeriodCapacityLimit.objects.create(
            product=product,
            start_date=date(2026, 5, 1),
            end_date=date(2026, 5, 7),
            capacity=1,
            tenant=self.tenant,
        )
        breakdown = get_capacity_breakdown(product, DAY, self.tenant)
        periods = [layer for layer in breakdown.layers if layer.kind == "period"]
        self.assertEqual(len(periods), 1)
        self.assertEqual((periods[0].window_start, periods[0].window_end), (WEEK_MON, WEEK_SUN))
        self.assertEqual(periods[0].capacity, 8)
        self.assertTrue(periods[0].binding)
        self.assertEqual(breakdown.effective_available, 8)

    def test_delivery_orders_count_in_breakdown(self) -> None:
        """Bezorg-orders tellen mee op fulfilment-datum (hotfix-gedrag geborgd)."""
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=10)
        order = self._make_delivery_order(self.tenant, self.customer, delivery_date=DAY)
        self._make_line(order, product, 7)
        breakdown = get_capacity_breakdown(product, DAY, self.tenant)
        day_fixed = self._layer(breakdown, "day_fixed")
        self.assertEqual(day_fixed.ordered, 7)
        self.assertEqual(breakdown.effective_available, 3)

    def test_effective_matches_engine_mixed_scenario(self) -> None:
        """Waarheids-contract met alle lagen gevuld: de dag-instelling wint van alles."""
        product = Product.objects.create(
            name="Stol", tenant=self.tenant, daily_capacity=20, weekly_capacity=50
        )
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=18, tenant=self.tenant
        )
        PeriodCapacityLimit.objects.create(
            product=product,
            start_date=WEEK_MON,
            end_date=WEEK_SUN,
            capacity=30,
            tenant=self.tenant,
        )
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(o_mon, product, 25)
        o_day = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        self._make_line(o_day, product, 2)
        delivery = self._make_delivery_order(self.tenant, self.customer, delivery_date=DAY)
        self._make_line(delivery, product, 1)

        breakdown = get_capacity_breakdown(product, DAY, self.tenant)
        self.assertEqual(breakdown.effective_available, get_availability(product, DAY, self.tenant))
        binding = [layer for layer in breakdown.layers if layer.binding]
        self.assertEqual(len(binding), 1)
        # dag-instelling 18 min 3 besteld die dag = 15; week (50) en bereik (30)
        # zouden strenger uitpakken, maar gelden op een override-dag niet.
        self.assertEqual(binding[0].kind, "day_override")
        self.assertEqual(breakdown.effective_available, 15)

    def test_variant_resolves_via_capacity_root(self) -> None:
        """Een variant toont de lagen van zijn capacity_root."""
        parent = Product.objects.create(name="Desem", tenant=self.tenant, daily_capacity=10)
        variant = Product.objects.create(name="Desem groot", tenant=self.tenant, parent=parent)
        order = self._make_order(self.tenant, self.customer, pickup_date=DAY)
        self._make_line(order, variant, 4)
        breakdown = get_capacity_breakdown(variant, DAY, self.tenant)
        day_fixed = self._layer(breakdown, "day_fixed")
        self.assertEqual(day_fixed.capacity, 10)
        self.assertEqual(day_fixed.ordered, 4)
        self.assertEqual(breakdown.effective_available, 6)

    def test_root_id_is_the_parent_for_a_variant(self) -> None:
        """root_id wijst naar de capacity_root, zodat het bewerk-pad daar schrijft."""
        parent = Product.objects.create(name="Desem", tenant=self.tenant, daily_capacity=10)
        variant = Product.objects.create(name="Desem groot", tenant=self.tenant, parent=parent)
        self.assertEqual(get_capacity_breakdown(variant, DAY, self.tenant).root_id, parent.pk)
        self.assertEqual(get_capacity_breakdown(parent, DAY, self.tenant).root_id, parent.pk)


class SetDailyCapacityOverrideTests(MadeFlowTestCase):
    """set_daily_capacity_override: single source voor zetten/wissen + audit."""

    def _override(self, product: Product) -> int | None:
        return (
            DailyCapacityOverride.objects.filter(product=product, date=DAY, tenant=self.tenant)
            .values_list("capacity", flat=True)
            .first()
        )

    def _log_count(self) -> int:
        return ActivityLog.objects.filter(
            tenant=self.tenant, action="capacity_limit_updated"
        ).count()

    def test_set_creates_override_and_logs(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        old = set_daily_capacity_override(product, DAY, 15, self.tenant, self.user)
        self.assertIsNone(old)
        self.assertEqual(self._override(product), 15)
        self.assertEqual(self._log_count(), 1)
        entry = ActivityLog.objects.get(tenant=self.tenant, action="capacity_limit_updated")
        self.assertEqual(entry.changes["capacity"], {"old": None, "new": 15})
        self.assertEqual(entry.changes["datum"], DAY.isoformat())

    def test_update_changes_existing_row(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        set_daily_capacity_override(product, DAY, 15, self.tenant, self.user)
        old = set_daily_capacity_override(product, DAY, 8, self.tenant, self.user)
        self.assertEqual(old, 15)
        self.assertEqual(self._override(product), 8)
        self.assertEqual(DailyCapacityOverride.objects.filter(product=product, date=DAY).count(), 1)

    def test_none_deletes_override(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        set_daily_capacity_override(product, DAY, 15, self.tenant, self.user)
        set_daily_capacity_override(product, DAY, None, self.tenant, self.user)
        self.assertIsNone(self._override(product))
        self.assertEqual(self._log_count(), 2)

    def test_zero_is_a_number(self) -> None:
        """Nul is een aantal: override 0 blijft een rij (uitverkocht)."""
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        set_daily_capacity_override(product, DAY, 0, self.tenant, self.user)
        self.assertEqual(self._override(product), 0)

    def test_unchanged_value_logs_nothing(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        set_daily_capacity_override(product, DAY, 15, self.tenant, self.user)
        set_daily_capacity_override(product, DAY, 15, self.tenant, self.user)
        self.assertEqual(self._log_count(), 1)

    def test_variant_writes_on_capacity_root(self) -> None:
        parent = Product.objects.create(name="Desem", tenant=self.tenant)
        variant = Product.objects.create(name="Desem groot", tenant=self.tenant, parent=parent)
        set_daily_capacity_override(variant, DAY, 6, self.tenant, self.user)
        self.assertEqual(self._override(parent), 6)
        self.assertIsNone(self._override(variant))


class SetDailyCapacityOverrideTenantTests(TwoTenantTestCase):
    """De service raakt nooit een rij van een andere tenant."""

    def test_other_tenant_row_untouched(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        other_product = Product.objects.create(name="Brood", tenant=self.other_tenant)
        DailyCapacityOverride.objects.create(
            product=other_product, date=DAY, capacity=9, tenant=self.other_tenant
        )
        set_daily_capacity_override(product, DAY, None, self.tenant, self.user)
        self.assertTrue(
            DailyCapacityOverride.objects.filter(
                product=other_product, date=DAY, tenant=self.other_tenant, capacity=9
            ).exists()
        )


class CapacityBreakdownTenantTests(_OrderHelperMixin, TwoTenantTestCase):
    """Breakdown telt niets van een andere tenant mee (fail-closed isolatie)."""

    def test_other_tenant_orders_and_override_do_not_leak(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=10)
        other_product = Product.objects.create(
            name="Brood", tenant=self.other_tenant, daily_capacity=10
        )
        DailyCapacityOverride.objects.create(
            product=other_product, date=DAY, capacity=2, tenant=self.other_tenant
        )
        other_order = self._make_order(self.other_tenant, self.other_customer, pickup_date=DAY)
        self._make_line(other_order, other_product, 8)

        breakdown = get_capacity_breakdown(product, DAY, self.tenant)
        day_fixed = next(layer for layer in breakdown.layers if layer.kind == "day_fixed")
        day_override = next(layer for layer in breakdown.layers if layer.kind == "day_override")
        self.assertEqual(day_fixed.ordered, 0)
        self.assertIsNone(day_override.capacity)
        self.assertEqual(breakdown.effective_available, 10)


class BreakdownTweeGetallenTests(_OrderHelperMixin, MadeFlowTestCase):
    """Week- en periode-lagen dragen de begrenzende EN de werkelijke telling.

    ``ordered`` begrenst (zonder override-dagen), ``ordered_total`` informeert
    (met), ``exceeds_by`` is het verschil met de cap. Zonder die tweede telling
    kan de modal niet melden dat de bakker boven zijn weekplan uitkomt.
    """

    def _layer(self, breakdown: CapacityBreakdown, kind: str) -> CapacityLayerInfo:
        return next(layer for layer in breakdown.layers if layer.kind == kind)

    def test_week_carries_both_counts_when_over_plan(self) -> None:
        """Weekplan 11, donderdag dag-instelling 30 met 30 besteld, maandag 7."""
        thursday = WEEK_MON + timedelta(days=3)
        friday = WEEK_MON + timedelta(days=4)
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=11)
        DailyCapacityOverride.objects.create(
            product=product, date=thursday, capacity=30, tenant=self.tenant
        )
        o_thu = self._make_order(self.tenant, self.customer, pickup_date=thursday)
        self._make_line(o_thu, product, 30)
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(o_mon, product, 7)

        week = self._layer(get_capacity_breakdown(product, friday, self.tenant), "week")

        self.assertEqual(week.ordered, 7)  # begrenst
        self.assertEqual(week.ordered_total, 37)  # informeert
        self.assertEqual(week.available, 4)
        self.assertEqual(week.exceeds_by, 26)  # 37 - 11

    def test_exceeds_by_is_zero_when_it_still_fits(self) -> None:
        """Past alles binnen het plan: 0, niet None. Nul is een antwoord."""
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=20)
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(o_mon, product, 8)

        week = self._layer(get_capacity_breakdown(product, DAY, self.tenant), "week")

        self.assertEqual(week.ordered, 8)
        self.assertEqual(week.ordered_total, 8)
        self.assertEqual(week.exceeds_by, 0)

    def test_layer_without_capacity_has_both_fields_none(self) -> None:
        product = Product.objects.create(name="Stol", tenant=self.tenant, daily_capacity=10)

        week = self._layer(get_capacity_breakdown(product, DAY, self.tenant), "week")

        self.assertIsNone(week.capacity)
        self.assertIsNone(week.exceeds_by)

    def test_day_rows_have_no_second_count(self) -> None:
        """Op een dag-rij is het onderscheid betekenisloos: beide velden None."""
        product = Product.objects.create(name="Brood", tenant=self.tenant, daily_capacity=10)
        DailyCapacityOverride.objects.create(
            product=product, date=DAY, capacity=4, tenant=self.tenant
        )
        breakdown = get_capacity_breakdown(product, DAY, self.tenant)

        for kind in ("day_fixed", "day_override"):
            layer = self._layer(breakdown, kind)
            self.assertIsNone(layer.ordered_total, kind)
            self.assertIsNone(layer.exceeds_by, kind)

    def test_period_behaves_like_the_week(self) -> None:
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
            product=product, date=thursday, capacity=25, tenant=self.tenant
        )
        o_thu = self._make_order(self.tenant, self.customer, pickup_date=thursday)
        self._make_line(o_thu, product, 25)
        o_mon = self._make_order(self.tenant, self.customer, pickup_date=WEEK_MON)
        self._make_line(o_mon, product, 6)

        period = self._layer(get_capacity_breakdown(product, friday, self.tenant), "period")

        self.assertEqual(period.ordered, 6)
        self.assertEqual(period.ordered_total, 31)
        self.assertEqual(period.exceeds_by, 21)

    def test_second_count_never_drives_availability(self) -> None:
        """ordered_total staat hoog, maar effective_available volgt ordered."""
        thursday = WEEK_MON + timedelta(days=3)
        friday = WEEK_MON + timedelta(days=4)
        product = Product.objects.create(name="Stol", tenant=self.tenant, weekly_capacity=11)
        DailyCapacityOverride.objects.create(
            product=product, date=thursday, capacity=30, tenant=self.tenant
        )
        o_thu = self._make_order(self.tenant, self.customer, pickup_date=thursday)
        self._make_line(o_thu, product, 30)

        breakdown = get_capacity_breakdown(product, friday, self.tenant)

        self.assertEqual(self._layer(breakdown, "week").ordered_total, 30)
        self.assertEqual(breakdown.effective_available, 11)
        self.assertEqual(
            breakdown.effective_available, get_availability(product, friday, self.tenant)
        )


class BereideStandBreakdownTests(_PreparedBase):
    """Ligt het deeg vast, dan geeft de breakdown hetzelfde getal als de webshop.

    Hergebruikt de bereidings-fixture (bakdag woensdag, verkoop do/vr, vastleg
    06:00) uit ``test_services_prepared_layer``: FrozenTime staat op die woensdag
    na 06:00, dus de eerste lezer legt het deeg vast.
    """

    def _layer(self, breakdown: CapacityBreakdown, kind: str) -> CapacityLayerInfo | None:
        return next((layer for layer in breakdown.layers if layer.kind == kind), None)

    def test_venster_volgt_de_bereide_stand_zoals_de_webshop(self) -> None:
        """Stand 11 (9 besteld + 2 extra), dus nog 2 - ook al zou de planning 0 zeggen.

        Dit is de Korenschoof-situatie van za 12 dec (dagpaneel 2, venster 19): het venster
        telde de stand niet. Met een daglimiet die lager is dan de stand bewijzen
        we dat de planning wordt weggedrukt, niet alleen geminimaliseerd.
        """
        self.brood.daily_capacity = 1  # zou zonder bereide stand 0 vrij geven
        self.brood.weekly_capacity = 1
        self.brood.save(update_fields=["daily_capacity", "weekly_capacity"])
        self._bestel(DONDERDAG, 9)
        self._extra(DONDERDAG, 2)

        breakdown = get_capacity_breakdown(self.brood, DONDERDAG, self.tenant)

        prepared = self._layer(breakdown, "prepared")
        assert prepared is not None
        self.assertEqual(prepared.capacity, 11)
        self.assertEqual(prepared.ordered, 9)
        self.assertEqual(prepared.available, 2)
        self.assertTrue(prepared.binding)
        # De planning blijft zichtbaar maar bindt niet meer.
        day_fixed = self._layer(breakdown, "day_fixed")
        assert day_fixed is not None
        self.assertEqual(day_fixed.capacity, 1)
        self.assertFalse(day_fixed.binding)
        week = self._layer(breakdown, "week")
        assert week is not None
        self.assertFalse(week.binding)
        self.assertEqual(breakdown.effective_available, 2)
        self.assertEqual(
            breakdown.effective_available,
            get_availability(self.brood, DONDERDAG, self.tenant),
        )
        # Het vastlegmoment is gevuld voor de "deeg ligt vast sinds"-melding.
        self.assertIsNotNone(breakdown.prepared_since)

    def test_zonder_bereide_stand_bindt_de_planning_gewoon(self) -> None:
        """Een product buiten de deegpot heeft geen stand; de planning blijft leidend."""
        los = self._product("Losbrood")
        los.daily_capacity = 20
        los.save(update_fields=["daily_capacity"])
        self._bestel(DONDERDAG, 5, product=los)

        breakdown = get_capacity_breakdown(los, DONDERDAG, self.tenant)

        self.assertIsNone(self._layer(breakdown, "prepared"))
        self.assertIsNone(breakdown.prepared_since)
        day_fixed = self._layer(breakdown, "day_fixed")
        assert day_fixed is not None
        self.assertTrue(day_fixed.binding)
        self.assertEqual(breakdown.effective_available, 15)
        self.assertEqual(
            breakdown.effective_available,
            get_availability(los, DONDERDAG, self.tenant),
        )

    def test_bereide_stand_telt_niet_voor_een_dag_buiten_de_bakgroep(self) -> None:
        """Een verkoopdag die niet bij deze bereiding hoort krijgt geen prepared-rij."""
        self.brood.daily_capacity = 20
        self.brood.save(update_fields=["daily_capacity"])
        self._bestel(DONDERDAG, 9)
        self._extra(DONDERDAG, 2)

        buiten = date(2026, 5, 9)  # zaterdag, buiten verkoopdagen do/vr
        breakdown = get_capacity_breakdown(self.brood, buiten, self.tenant)

        self.assertIsNone(self._layer(breakdown, "prepared"))
        self.assertEqual(
            breakdown.effective_available,
            get_availability(self.brood, buiten, self.tenant),
        )

    def test_andere_tenant_telt_niet_mee_in_de_stand(self) -> None:
        """De bestellingen van een andere bakkerij raken de stand van deze niet."""
        vreemd = self._product("Vreemd", self.other_tenant)
        self._bestel(DONDERDAG, 20, product=vreemd)
        self._bestel(DONDERDAG, 9)
        self._extra(DONDERDAG, 2)

        breakdown = get_capacity_breakdown(self.brood, DONDERDAG, self.tenant)

        prepared = self._layer(breakdown, "prepared")
        assert prepared is not None
        self.assertEqual(prepared.ordered, 9)
        self.assertEqual(prepared.available, 2)
