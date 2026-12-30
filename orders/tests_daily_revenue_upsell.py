"""Tests voor dagomzet-reparatie bij later toegevoegde orderregels (kassa-upsell)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import DailyRevenue, Order, OrderLine, PickupLocation
from orders.services.daily_revenue import generate_daily_revenue
from orders.services.daily_revenue_correction import (
    create_daily_revenue_plus_correction,
    handle_order_cancellation_for_daily_revenue,
    handle_order_lines_added_for_daily_revenue,
)
from products.models import Product

TARGET_DATE = date(2026, 3, 15)
LOGGER = "orders.services.daily_revenue_correction"


class _DailyRevenueUpsellBase(MadeFlowTestCase):
    """Gedeelde fixtures en helpers, gespiegeld van tests_daily_revenue_correction."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        self.croissant = Product.objects.create(
            tenant=self.tenant, name="Croissant", vat_category=self.vat_laag
        )

    def _create_order_with_lines(self, **kwargs: object) -> Order:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "completed",
            "order_date": timezone.make_aware(datetime.combine(TARGET_DATE, datetime.min.time())),
            "pickup_date": TARGET_DATE,
            "pickup_location": self.location,
            "total": Decimal("7.63"),
            "total_tax": Decimal("0.63"),
            "payment_method": "mollie",
        }
        defaults.update(kwargs)
        order = Order.objects.create(**defaults)
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("7.00"),
            total_price=Decimal("7.00"),
            total_tax=Decimal("0.63"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def _add_saved_line(self, order: Order, quantity: int = 1) -> OrderLine:
        """Voeg een croissant-regel toe zoals add_order_line dat doet (3.00 excl/stuk)."""
        line = OrderLine.objects.create(
            order=order,
            product=self.croissant,
            quantity=quantity,
            unit_price=Decimal("3.00"),
            total_price=Decimal("3.00") * quantity,
            total_tax=Decimal("0.27") * quantity,
            tax_rate=Decimal("0.0900"),
        )
        order.total = (order.total or Decimal("0.00")) + Decimal("3.27") * quantity
        order.total_tax = (order.total_tax or Decimal("0.00")) + Decimal("0.27") * quantity
        order.save(update_fields=["total", "total_tax"])
        return line

    def _generate_synced_dr(self) -> DailyRevenue:
        generate_daily_revenue(self.tenant, TARGET_DATE)
        dr = DailyRevenue.objects.get(tenant=self.tenant, date=TARGET_DATE, is_correction=False)
        dr.mark_synced("ext-123")
        return dr


class UpsellWithoutDailyRevenueTests(_DailyRevenueUpsellBase):
    """Scenario 0: order zit (nog) niet in een dagomzet."""

    def test_order_without_daily_revenue_does_nothing(self) -> None:
        """Geen dagomzet: functie doet niets, cron pakt de regels vanzelf op."""
        order = self._create_order_with_lines()
        added = self._add_saved_line(order)

        result = handle_order_lines_added_for_daily_revenue(order, [added])

        assert result is None
        assert not DailyRevenue.objects.filter(tenant=self.tenant).exists()


class UpsellBeforeSyncTests(_DailyRevenueUpsellBase):
    """Scenario 1: dagomzet nog niet gesyncet -> herberekenen."""

    def test_recalculates_totals_with_added_line(self) -> None:
        """Herberekend totaal = oude regels + nieuwe regels; order blijft gekoppeld."""
        order = self._create_order_with_lines()
        generate_daily_revenue(self.tenant, TARGET_DATE)
        order.refresh_from_db()
        added = self._add_saved_line(order)

        result = handle_order_lines_added_for_daily_revenue(order, [added])

        assert result is None  # geen correctie-record, herberekening in-place
        dr = DailyRevenue.objects.get(tenant=self.tenant, date=TARGET_DATE, is_correction=False)
        assert dr.total_excl_vat == Decimal("10.00")
        assert dr.total_vat == Decimal("0.90")
        assert dr.total_incl_vat == Decimal("10.90")
        assert dr.order_count == 1
        assert dr.payment_breakdown == [{"method": "mollie", "amount": "10.90"}]
        assert dr.vat_breakdown == [{"rate": "0.0900", "base": "10.00", "amount": "0.90"}]
        order.refresh_from_db()
        assert order.daily_revenue == dr  # blijft gekoppeld (anders dan annulering)

    def test_recalculate_repeated_call_idempotent(self) -> None:
        """Twee keer dezelfde toevoeging aanbieden boekt niet dubbel."""
        order = self._create_order_with_lines()
        generate_daily_revenue(self.tenant, TARGET_DATE)
        order.refresh_from_db()
        added = self._add_saved_line(order)

        handle_order_lines_added_for_daily_revenue(order, [added])
        handle_order_lines_added_for_daily_revenue(order, [added])

        dr = DailyRevenue.objects.get(tenant=self.tenant, date=TARGET_DATE, is_correction=False)
        assert dr.total_excl_vat == Decimal("10.00")
        assert dr.total_incl_vat == Decimal("10.90")
        assert DailyRevenue.objects.filter(tenant=self.tenant).count() == 1
        assert not DailyRevenue.objects.filter(is_correction=True).exists()


class UpsellAfterSyncTests(_DailyRevenueUpsellBase):
    """Scenario 2: dagomzet gesyncet -> positieve correctie met alleen het verschil."""

    def test_creates_positive_correction_with_delta_only(self) -> None:
        """Correctie bevat alleen de toegevoegde regels; origineel onaangetast."""
        order = self._create_order_with_lines()
        dr = self._generate_synced_dr()
        order.refresh_from_db()
        added = self._add_saved_line(order)

        correction = handle_order_lines_added_for_daily_revenue(order, [added])

        assert correction is not None
        assert correction.is_correction is True
        assert correction.total_excl_vat == Decimal("3.00")
        assert correction.total_vat == Decimal("0.27")
        assert correction.total_incl_vat == Decimal("3.27")
        dr.refresh_from_db()
        assert dr.total_excl_vat == Decimal("7.00")  # origineel onaangetast
        order.refresh_from_db()
        assert order.daily_revenue == dr  # blijft gekoppeld (anders dan annulering)

    def test_correction_format_mirrors_cancellation(self) -> None:
        """Zelfde vorm als annuleringscorrecties: velden, breakdowns, omschrijving."""
        order = self._create_order_with_lines()
        self._generate_synced_dr()
        order.refresh_from_db()
        added = self._add_saved_line(order)

        correction = handle_order_lines_added_for_daily_revenue(order, [added])

        assert correction is not None
        assert correction.correction_order == order
        assert correction.accounting_sync_status == "pending"
        assert correction.order_count == 0
        assert correction.date == TARGET_DATE
        assert correction.location == self.location
        assert correction.payment_breakdown == [{"method": "mollie", "amount": "3.27"}]
        assert correction.category_breakdown == [
            {
                "ledger_category": "0000",
                "category_name": "Overig",
                "excl_vat": "3.00",
                "tax": "0.27",
            }
        ]
        assert correction.vat_breakdown == [{"rate": "0.0900", "base": "3.00", "amount": "0.27"}]
        export = correction.to_export_dict()
        assert "Correctie dagomzet MadeFlow" in export["description"]

    def test_repeated_call_creates_no_second_correction(self) -> None:
        """Idempotentie: tweede aanroep met dezelfde regels boekt niet dubbel."""
        order = self._create_order_with_lines()
        self._generate_synced_dr()
        order.refresh_from_db()
        added = self._add_saved_line(order)

        first = handle_order_lines_added_for_daily_revenue(order, [added])
        second = handle_order_lines_added_for_daily_revenue(order, [added])

        assert first is not None
        assert second is None
        assert DailyRevenue.objects.filter(is_correction=True).count() == 1

    def test_merge_delta_with_unsaved_copy(self) -> None:
        """Dedupe-merge: delta als onbewaarde regel-kopie, correctie alleen de delta."""
        order = self._create_order_with_lines()
        self._add_saved_line(order, quantity=2)  # croissants stonden al op de order
        self._generate_synced_dr()
        order.refresh_from_db()
        # Merge: kassa hoogt de bestaande croissant-regel op (zoals add_order_line).
        line = order.lines.get(product=self.croissant)
        line.quantity = 3
        line.total_price = Decimal("9.00")
        line.total_tax = Decimal("0.81")
        line.save(update_fields=["quantity", "total_price", "total_tax"])
        delta_copy = OrderLine(
            order=order,
            product=self.croissant,
            quantity=1,
            unit_price=Decimal("3.00"),
            total_price=Decimal("3.00"),
            total_tax=Decimal("0.27"),
            tax_rate=Decimal("0.0900"),
        )

        correction = handle_order_lines_added_for_daily_revenue(order, [delta_copy])

        assert correction is not None
        assert correction.total_excl_vat == Decimal("3.00")
        assert correction.total_incl_vat == Decimal("3.27")
        assert order.lines.count() == 2  # de kopie is niet per ongeluk opgeslagen

    def test_unexplained_drift_fails_closed(self) -> None:
        """Dag-delta wijkt af van de toegevoegde regels: niets boeken, warning."""
        order1 = self._create_order_with_lines()
        order2 = self._create_order_with_lines()
        dr = self._generate_synced_dr()
        order1.refresh_from_db()
        added = self._add_saved_line(order1)
        # Onverklaarde drift: een edit veranderde order2 na de sync, zonder correctie.
        line2 = order2.lines.get()
        line2.total_price = Decimal("8.00")
        line2.total_tax = Decimal("0.72")
        line2.save(update_fields=["total_price", "total_tax"])

        with self.assertLogs(LOGGER, level="WARNING"):
            result = handle_order_lines_added_for_daily_revenue(order1, [added])

        assert result is None
        assert not DailyRevenue.objects.filter(is_correction=True).exists()
        dr.refresh_from_db()
        assert dr.total_excl_vat == Decimal("14.00")  # origineel onaangetast


class UpsellEdgeCaseTests(_DailyRevenueUpsellBase):
    """Fail-closed randgevallen."""

    def test_empty_added_lines_books_nothing(self) -> None:
        """Lege toevoeging: geen correctie, geen crash."""
        order = self._create_order_with_lines()
        self._generate_synced_dr()
        order.refresh_from_db()

        result = handle_order_lines_added_for_daily_revenue(order, [])

        assert result is None
        assert not DailyRevenue.objects.filter(is_correction=True).exists()

    def test_unknown_sync_status_books_nothing(self) -> None:
        """Onbekende sync-status: niets geboekt, niets herberekend, warning."""
        order = self._create_order_with_lines()
        generate_daily_revenue(self.tenant, TARGET_DATE)
        dr = DailyRevenue.objects.get(tenant=self.tenant, date=TARGET_DATE, is_correction=False)
        dr.accounting_sync_status = "in_review"
        dr.save(update_fields=["accounting_sync_status"])
        order.refresh_from_db()
        added = self._add_saved_line(order)

        with self.assertLogs(LOGGER, level="WARNING"):
            result = handle_order_lines_added_for_daily_revenue(order, [added])

        assert result is None
        dr.refresh_from_db()
        assert dr.total_excl_vat == Decimal("7.00")  # niet herberekend
        assert not DailyRevenue.objects.filter(is_correction=True).exists()


class UpsellWithPlusCorrectionTests(_DailyRevenueUpsellBase):
    """Nieuw model: een plus-correctie van een NA-KOMENDE order op dezelfde dag.

    Het vastloper-vangnet boekt een laat binnenkomende order als aparte
    plus-correctie (``correction_order`` leeg, order aan het correctie-record
    gekoppeld). Die mag de dag-delta-guard van een upsell op een ANDERE order
    niet vergiftigen: de guard telt de hele dag aan beide kanten (orders aan elk
    record van de dag tegen ``lines_excl_vat`` van alle records), dus de plus en
    haar orders vallen tegen elkaar weg.
    """

    def test_upsell_books_delta_despite_plus_correction_same_day(self) -> None:
        """Plus-correctie op dezelfde dag/locatie -> upsell boekt nog steeds de delta."""
        order = self._create_order_with_lines()
        dr = self._generate_synced_dr()  # synced dagomzet met alleen `order` (7.00 excl)
        order.refresh_from_db()

        # Na-komende order op dezelfde dag/locatie -> plus-correctie (vastloper-vangnet).
        late = self._create_order_with_lines()
        plus = create_daily_revenue_plus_correction(dr, [late])
        assert plus.correction_order is None  # plus-correctie heeft geen trigger-order
        assert plus.total_excl_vat == Decimal("7.00")

        added = self._add_saved_line(order)
        correction = handle_order_lines_added_for_daily_revenue(order, [added])

        assert correction is not None  # met de oude guard zou de plus-correctie hem blokkeren
        assert correction.correction_order == order
        assert correction.total_excl_vat == Decimal("3.00")  # alleen de upsell-delta
        dr.refresh_from_db()
        assert dr.total_excl_vat == Decimal("7.00")  # origineel onaangetast

    def test_upsell_boekt_na_geannuleerde_nagekomen_order(self) -> None:
        """Nagekomen order geboekt als plus-correctie, gesynct en daarna geannuleerd.

        De annulering levert een min-correctie MET trigger-order (de nagekomen order)
        op dezelfde dag. Die mag de guard van een upsell op een andere order niet
        laten weigeren: de plus en de min heffen elkaar op.
        """
        order = self._create_order_with_lines()
        dr = self._generate_synced_dr()
        order.refresh_from_db()
        late = self._create_order_with_lines()
        plus = create_daily_revenue_plus_correction(dr, [late])
        plus.mark_synced("ext-plus")
        late.refresh_from_db()
        min_correctie = handle_order_cancellation_for_daily_revenue(late)
        assert min_correctie is not None
        assert min_correctie.correction_order == late

        added = self._add_saved_line(order)
        correction = handle_order_lines_added_for_daily_revenue(order, [added])

        assert correction is not None
        assert correction.correction_order == order
        assert correction.total_excl_vat == Decimal("3.00")
        # Tweede aanroep: al geboekt, geen tweede correctie.
        assert handle_order_lines_added_for_daily_revenue(order, [added]) is None
        assert DailyRevenue.objects.filter(correction_order=order).count() == 1

    def test_upsell_op_nagekomen_order_zelf(self) -> None:
        """Upsell op de nagekomen order (gekoppeld aan de gesyncte plus-correctie) boekt."""
        order = self._create_order_with_lines()
        dr = self._generate_synced_dr()
        late = self._create_order_with_lines()
        plus = create_daily_revenue_plus_correction(dr, [late])
        plus.mark_synced("ext-plus")
        late.refresh_from_db()
        order.refresh_from_db()

        added = self._add_saved_line(late)
        correction = handle_order_lines_added_for_daily_revenue(late, [added])

        assert correction is not None
        assert correction.total_excl_vat == Decimal("3.00")
        assert handle_order_lines_added_for_daily_revenue(late, [added]) is None


class UpsellTenantIsolationTests(_DailyRevenueUpsellBase, TwoTenantTestCase):
    """Reparatie raakt alleen de dagomzet van de eigen tenant."""

    def setUp(self) -> None:
        super().setUp()
        self.other_product = Product.objects.create(
            tenant=self.other_tenant, name="Brood B", vat_category=self.other_vat_laag
        )

    def _create_other_tenant_order(self) -> Order:
        order = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="completed",
            order_date=timezone.make_aware(datetime.combine(TARGET_DATE, datetime.min.time())),
            pickup_date=TARGET_DATE,
            total=Decimal("7.63"),
            total_tax=Decimal("0.63"),
            payment_method="mollie",
        )
        OrderLine.objects.create(
            order=order,
            product=self.other_product,
            quantity=1,
            unit_price=Decimal("7.00"),
            total_price=Decimal("7.00"),
            total_tax=Decimal("0.63"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def test_correction_ignores_other_tenant_same_day(self) -> None:
        """Guard en boeking tellen alleen eigen-tenant records mee (zelfde dag, locatie None)."""
        own = self._create_order_with_lines(pickup_location=None)
        generate_daily_revenue(self.tenant, TARGET_DATE)
        own.refresh_from_db()
        own_dr = own.daily_revenue
        assert own_dr is not None
        own_dr.mark_synced("ext-1")

        other = self._create_other_tenant_order()
        generate_daily_revenue(self.other_tenant, TARGET_DATE)
        other.refresh_from_db()
        other_dr = other.daily_revenue
        assert other_dr is not None
        other_dr.mark_synced("ext-2")
        # Correctie bij de ANDERE tenant op dezelfde dag/locatie: mag de
        # dag-delta-guard van de eigen tenant niet beinvloeden.
        DailyRevenue.objects.create(
            tenant=self.other_tenant,
            date=TARGET_DATE,
            location=None,
            is_correction=True,
            total_excl_vat=Decimal("-5.00"),
            total_vat=Decimal("-0.45"),
            total_incl_vat=Decimal("-5.45"),
            accounting_sync_status="pending",
        )

        added = self._add_saved_line(own)
        correction = handle_order_lines_added_for_daily_revenue(own, [added])

        assert correction is not None  # zonder tenant-filter zou de guard weigeren
        assert correction.tenant == self.tenant
        assert correction.total_excl_vat == Decimal("3.00")
        other_dr.refresh_from_db()
        assert other_dr.total_excl_vat == Decimal("7.00")  # onaangetast
        assert (
            DailyRevenue.objects.filter(tenant=self.other_tenant, is_correction=True).count() == 1
        )

    def test_order_tenant_mismatch_fails_closed(self) -> None:
        """Order van andere tenant dan de dagomzet: niets geboekt, warning."""
        own = self._create_order_with_lines(pickup_location=None)
        generate_daily_revenue(self.tenant, TARGET_DATE)
        own.refresh_from_db()
        own_dr = own.daily_revenue
        assert own_dr is not None
        own_dr.mark_synced("ext-1")

        other = self._create_other_tenant_order()
        other.daily_revenue = own_dr  # kruislings gekoppeld; mag niet voorkomen
        other.save(update_fields=["daily_revenue"])
        delta_copy = OrderLine(
            order=other,
            product=self.other_product,
            quantity=1,
            unit_price=Decimal("3.00"),
            total_price=Decimal("3.00"),
            total_tax=Decimal("0.27"),
            tax_rate=Decimal("0.0900"),
        )

        with self.assertLogs(LOGGER, level="WARNING"):
            result = handle_order_lines_added_for_daily_revenue(other, [delta_copy])

        assert result is None
        assert not DailyRevenue.objects.filter(is_correction=True).exists()
