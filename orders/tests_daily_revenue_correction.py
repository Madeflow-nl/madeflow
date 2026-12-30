"""Tests for dagomzet correctie-boekingen bij annulering en refund."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from unittest.mock import patch

from django.db import IntegrityError
from django.db.models import Sum
from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from orders.models import DailyRevenue, Order, OrderLine, PickupLocation
from orders.services.daily_revenue import generate_daily_revenue
from orders.services.daily_revenue_correction import handle_order_cancellation_for_daily_revenue
from orders.services.invoice_service import create_invoice_for_order, create_invoice_for_orders
from orders.services.order_status import OrderStatusService
from products.models import Product


class CorrectionBeforeSyncTests(MadeFlowTestCase):
    """Tests: annulering VOOR sync -> dagomzet herberekend."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        self.target_date = date(2026, 3, 15)

    def _create_order_with_lines(self, **kwargs: object) -> Order:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "completed",
            "order_date": timezone.make_aware(
                datetime.combine(self.target_date, datetime.min.time())
            ),
            "pickup_date": self.target_date,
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

    def test_cancel_before_sync_recalculates(self) -> None:
        """Annulering voor sync: dagomzet herberekend, totalen correct."""
        order1 = self._create_order_with_lines()
        order2 = self._create_order_with_lines()
        generate_daily_revenue(self.tenant, self.target_date)

        order1.refresh_from_db()
        result = handle_order_cancellation_for_daily_revenue(order1)
        assert result is None  # scenario 1: geen correctie-record

        order1.refresh_from_db()
        assert order1.daily_revenue is None

        dr = DailyRevenue.objects.get(
            tenant=self.tenant, date=self.target_date, is_correction=False
        )
        assert dr.order_count == 1
        assert dr.total_excl_vat == Decimal("7.00")
        assert dr.total_vat == Decimal("0.63")

    def test_cancel_last_order_deletes_daily_revenue(self) -> None:
        """Herberekening tot 0 orders: DailyRevenue verwijderd."""
        order = self._create_order_with_lines()
        generate_daily_revenue(self.tenant, self.target_date)

        order.refresh_from_db()
        handle_order_cancellation_for_daily_revenue(order)

        assert not DailyRevenue.objects.filter(
            tenant=self.tenant, date=self.target_date, is_correction=False
        ).exists()

    def test_remaining_orders_correctly_aggregated(self) -> None:
        """Test herberekening: alle resterende orders correct geaggregeerd."""
        order1 = self._create_order_with_lines(total=Decimal("10.00"))
        order2 = self._create_order_with_lines(total=Decimal("20.00"))
        order3 = self._create_order_with_lines(total=Decimal("30.00"))
        generate_daily_revenue(self.tenant, self.target_date)

        order2.refresh_from_db()
        handle_order_cancellation_for_daily_revenue(order2)

        dr = DailyRevenue.objects.get(
            tenant=self.tenant, date=self.target_date, is_correction=False
        )
        assert dr.order_count == 2
        # Lines each have 7.00 excl, so 2 remaining = 14.00
        assert dr.total_excl_vat == Decimal("14.00")


class CorrectionAfterSyncTests(MadeFlowTestCase):
    """Tests: annulering NA sync -> correctie-record aangemaakt."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        self.target_date = date(2026, 3, 15)

    def _create_order_with_lines(self, **kwargs: object) -> Order:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "completed",
            "order_date": timezone.make_aware(
                datetime.combine(self.target_date, datetime.min.time())
            ),
            "pickup_date": self.target_date,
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

    def test_cancel_after_sync_creates_correction(self) -> None:
        """Annulering na sync: correctie-record aangemaakt met negatieve bedragen."""
        order = self._create_order_with_lines()
        generate_daily_revenue(self.tenant, self.target_date)

        # Markeer als gesyncet
        dr = DailyRevenue.objects.get(
            tenant=self.tenant, date=self.target_date, is_correction=False
        )
        dr.mark_synced("ext-123")

        order.refresh_from_db()
        correction = handle_order_cancellation_for_daily_revenue(order)
        assert correction is not None
        assert correction.is_correction is True
        assert correction.total_excl_vat == Decimal("-7.00")
        assert correction.total_vat == Decimal("-0.63")
        assert correction.total_incl_vat == Decimal("-7.63")
        assert correction.correction_order == order
        assert correction.accounting_sync_status == "pending"

    def test_refund_after_sync_creates_correction(self) -> None:
        """Refund na sync: zelfde correctie-logica als annulering."""
        order = self._create_order_with_lines()
        generate_daily_revenue(self.tenant, self.target_date)
        dr = DailyRevenue.objects.get(
            tenant=self.tenant, date=self.target_date, is_correction=False
        )
        dr.mark_synced("ext-123")

        order.refresh_from_db()
        correction = handle_order_cancellation_for_daily_revenue(order)
        assert correction is not None
        assert correction.is_correction is True

    def test_multiple_corrections_same_day(self) -> None:
        """Meerdere annuleringen zelfde dag: meerdere correctie-records."""
        order1 = self._create_order_with_lines()
        order2 = self._create_order_with_lines()
        generate_daily_revenue(self.tenant, self.target_date)
        dr = DailyRevenue.objects.get(
            tenant=self.tenant, date=self.target_date, is_correction=False
        )
        dr.mark_synced("ext-123")

        order1.refresh_from_db()
        order2.refresh_from_db()
        c1 = handle_order_cancellation_for_daily_revenue(order1)
        c2 = handle_order_cancellation_for_daily_revenue(order2)
        assert c1 is not None
        assert c2 is not None
        assert c1.pk != c2.pk

        corrections = DailyRevenue.objects.filter(is_correction=True)
        assert corrections.count() == 2

    def test_order_unlinked_after_correction(self) -> None:
        """Order.daily_revenue wordt ontkoppeld na correctie."""
        order = self._create_order_with_lines()
        generate_daily_revenue(self.tenant, self.target_date)
        dr = DailyRevenue.objects.get(
            tenant=self.tenant, date=self.target_date, is_correction=False
        )
        dr.mark_synced("ext-123")

        order.refresh_from_db()
        handle_order_cancellation_for_daily_revenue(order)
        order.refresh_from_db()
        assert order.daily_revenue is None

    def test_correction_export_dict_negative(self) -> None:
        """Correctie to_export_dict(): negatieve bedragen in output."""
        order = self._create_order_with_lines()
        generate_daily_revenue(self.tenant, self.target_date)
        dr = DailyRevenue.objects.get(
            tenant=self.tenant, date=self.target_date, is_correction=False
        )
        dr.mark_synced("ext-123")

        order.refresh_from_db()
        correction = handle_order_cancellation_for_daily_revenue(order)
        assert correction is not None
        export = correction.to_export_dict()
        assert "Correctie dagomzet MadeFlow" in export["description"]
        assert export["is_correction"] is True
        assert Decimal(export["total_incl_vat"]) < 0


class CorrectionEdgeCaseTests(MadeFlowTestCase):
    """Tests for edge cases in correction logic."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        self.target_date = date(2026, 3, 15)

    def test_cancel_order_without_daily_revenue(self) -> None:
        """Annulering van order ZONDER dagomzet: niets gebeurt."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=timezone.now(),
            pickup_date=self.target_date,
            total=Decimal("10.00"),
            payment_method="mollie",
        )
        result = handle_order_cancellation_for_daily_revenue(order)
        assert result is None

    def test_cancel_order_with_invoice(self) -> None:
        """Annulering van order MET factuur (niet dagomzet): niets gebeurt."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=timezone.now(),
            pickup_date=self.target_date,
            total=Decimal("10.00"),
            payment_method="on_account",
        )
        # No daily_revenue set
        result = handle_order_cancellation_for_daily_revenue(order)
        assert result is None


class OrderStatusServiceIntegrationTests(MadeFlowTestCase):
    """Tests that OrderStatusService hooks trigger dagomzet-correctie."""

    def setUp(self) -> None:
        super().setUp()
        # Demo flag off to allow side-effects
        self.tenant.is_demo = False
        self.tenant.save(update_fields=["is_demo"])

        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        self.target_date = date(2026, 3, 15)
        self.svc = OrderStatusService()

    def _create_processing_order_in_daily_revenue(self) -> Order:
        # mollie i.p.v. cod: sinds Fix 3 boekt cod pas omzet bij 'completed', dus een
        # cod+processing-order zou niet meer in de dagomzet belanden. mollie+processing
        # zit nog in REVENUE_STATUSES, zodat deze correctie-flow-tests intact blijven.
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.make_aware(datetime.combine(self.target_date, datetime.min.time())),
            pickup_date=self.target_date,
            pickup_location=self.location,
            total=Decimal("7.63"),
            total_tax=Decimal("0.63"),
            payment_method="mollie",
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("7.00"),
            total_price=Decimal("7.00"),
            total_tax=Decimal("0.63"),
            tax_rate=Decimal("0.0900"),
        )
        generate_daily_revenue(self.tenant, self.target_date)
        order.refresh_from_db()
        return order

    def test_cancelled_triggers_correction(self) -> None:
        """OrderStatusService cancelled -> dagomzet-correctie."""
        order = self._create_processing_order_in_daily_revenue()
        # Mark as synced to trigger correction scenario
        dr = order.daily_revenue
        assert dr is not None
        dr.mark_synced("ext-1")

        order.refresh_from_db()
        # processing -> cancelled is a valid transition
        self.svc.transition(order, "cancelled", via="test")

        corrections = DailyRevenue.objects.filter(is_correction=True)
        assert corrections.count() == 1

    def test_refunded_triggers_correction(self) -> None:
        """OrderStatusService refunded -> dagomzet-correctie."""
        order = self._create_processing_order_in_daily_revenue()
        dr = order.daily_revenue
        assert dr is not None
        dr.mark_synced("ext-1")

        order.refresh_from_db()
        # processing -> refunded is a valid transition
        self.svc.transition(order, "refunded", via="test")

        corrections = DailyRevenue.objects.filter(is_correction=True)
        assert corrections.count() == 1

    def test_hook_does_not_fail_fatally(self) -> None:
        """Hook in OrderStatusService mag NIET falen als dagomzet-correctie faalt."""
        order = self._create_processing_order_in_daily_revenue()
        # Unlink daily_revenue
        order.daily_revenue = None
        order.save(update_fields=["daily_revenue"])
        order.refresh_from_db()
        # Should not raise
        self.svc.transition(order, "cancelled", via="test")
        assert order.status == "cancelled"


class InvoiceAfterDailyRevenueTests(MadeFlowTestCase):
    """Fix 2: een factuur na een (gesyncte) dagomzet mag niet dubbel boeken."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.invoice_prefix = "TST"
        self.tenant.save()

        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        self.target_date = date(2026, 3, 15)

    def _order(self, **kwargs: object) -> Order:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "completed",
            "order_date": timezone.make_aware(
                datetime.combine(self.target_date, datetime.min.time())
            ),
            "pickup_date": self.target_date,
            "pickup_location": self.location,
            "total": Decimal("7.63"),
            "total_tax": Decimal("0.63"),
            "payment_method": "mollie",
            "billing_name": "Test Klant",
            "billing_email": "test@example.com",
            "billing_address_1": "Teststraat 1",
            "billing_postcode": "1234 AB",
            "billing_city": "Teststad",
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

    def test_invoice_after_synced_dr_creates_correction(self) -> None:
        order = self._order()
        generate_daily_revenue(self.tenant, self.target_date)
        order.refresh_from_db()
        dr = order.daily_revenue
        assert dr is not None
        dr.mark_synced("ext-1")

        invoice = create_invoice_for_order(order, tenant=self.tenant)

        order.refresh_from_db()
        assert order.invoice_id == invoice.id  # invoice-FK behouden (niet verloren door hook-save)
        assert order.daily_revenue_id is None  # ontkoppeld van de originele dagomzet
        corrections = DailyRevenue.objects.filter(is_correction=True)
        assert corrections.count() == 1
        correction = corrections.first()
        assert correction is not None
        assert correction.total_incl_vat < 0  # negatieve correctie-boeking

    def test_invoice_after_unsynced_dr_recalculates_no_correction(self) -> None:
        order_a = self._order()
        order_b = self._order()
        generate_daily_revenue(self.tenant, self.target_date)
        order_a.refresh_from_db()
        dr = order_a.daily_revenue
        assert dr is not None
        assert dr.accounting_sync_status not in ("synced", "failed_permanent")

        create_invoice_for_order(order_a, tenant=self.tenant)

        order_a.refresh_from_db()
        order_b.refresh_from_db()
        assert order_a.invoice_id is not None
        assert order_a.daily_revenue_id is None  # uit de dagomzet gehaald
        assert order_b.daily_revenue_id == dr.id  # de andere order blijft
        assert DailyRevenue.objects.filter(is_correction=True).count() == 0
        dr.refresh_from_db()
        assert dr.order_count == 1  # herberekend zonder order_a

    def test_no_double_count_after_invoice(self) -> None:
        order = self._order()
        generate_daily_revenue(self.tenant, self.target_date)
        order.refresh_from_db()
        assert order.daily_revenue is not None
        order.daily_revenue.mark_synced("ext-1")

        invoice = create_invoice_for_order(order, tenant=self.tenant)

        # Dagomzet (positief) + correctie (negatief) heffen elkaar op: de order telt
        # exact 1x, via de factuur, niet dubbel via de dagomzet.
        net = DailyRevenue.objects.aggregate(s=Sum("total_incl_vat"))["s"]
        assert net == Decimal("0.00")
        assert invoice.total_incl_vat == Decimal("7.63")

    def test_verzamelfactuur_shared_synced_dr(self) -> None:
        order_a = self._order()
        order_b = self._order()
        generate_daily_revenue(self.tenant, self.target_date)
        order_a.refresh_from_db()
        dr = order_a.daily_revenue
        assert dr is not None
        dr.mark_synced("ext-1")

        create_invoice_for_orders([order_a, order_b], tenant=self.tenant)

        order_a.refresh_from_db()
        order_b.refresh_from_db()
        assert order_a.daily_revenue_id is None
        assert order_b.daily_revenue_id is None
        assert order_a.invoice_id == order_b.invoice_id  # zelfde verzamelfactuur
        assert DailyRevenue.objects.filter(is_correction=True).count() == 2


class NaKomendeOrderVangnetTests(MadeFlowTestCase):
    """Vastloper-vangnet (Sentry 124013381): na-komende order op een bestaande dag.

    Nooit meer IntegrityError op de unieke (tenant, datum, locatie)-constraint:
    pending/failed -> merge, synced/failed_permanent -> plus-correctie, onbekende
    status -> fail-closed overslaan.
    """

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        self.target_date = date(2026, 3, 15)

    def _order(self, **kwargs: object) -> Order:
        order_dt = timezone.make_aware(datetime.combine(self.target_date, datetime.min.time()))
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "completed",
            "order_date": order_dt,
            "completed_at": order_dt,
            "pickup_date": self.target_date,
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

    def _existing_dr(self, status: str, **order_kwargs: object) -> DailyRevenue:
        """Genereer een DR voor target_date en zet hem op de gegeven sync-status."""
        self._order(**order_kwargs)
        (dr,) = generate_daily_revenue(self.tenant, self.target_date)
        dr.accounting_sync_status = status
        dr.save(update_fields=["accounting_sync_status"])
        return dr

    def _non_correction_count(self) -> int:
        return DailyRevenue.objects.filter(
            tenant=self.tenant, date=self.target_date, is_correction=False
        ).count()

    def test_late_order_on_pending_dr_merges(self) -> None:
        """Pad pending: na-komende order samengevoegd, geen extra niet-correctie-rij."""
        dr = self._existing_dr("pending")
        late = self._order(total=Decimal("12.00"))

        results = generate_daily_revenue(self.tenant, self.target_date)

        assert results == [dr]  # zelfde record, geen nieuwe rij
        dr.refresh_from_db()
        assert dr.order_count == 2
        late.refresh_from_db()
        assert late.daily_revenue_id == dr.pk
        assert self._non_correction_count() == 1

    def test_late_order_on_synced_dr_creates_plus_correction(self) -> None:
        """Pad synced: na-komende order -> positieve correctie-DR (pending, nachtcron pakt 'm)."""
        dr = self._existing_dr("synced")
        late = self._order()

        results = generate_daily_revenue(self.tenant, self.target_date)

        assert len(results) == 1
        correction = results[0]
        assert correction.is_correction is True
        assert correction.pk != dr.pk
        assert correction.order_count == 1
        assert correction.total_incl_vat > 0
        assert Decimal(correction.vat_breakdown[0]["amount"]) > 0  # balanceert, sign +1
        assert correction.accounting_sync_status == "pending"
        late.refresh_from_db()
        assert late.daily_revenue_id == correction.pk
        assert self._non_correction_count() == 1  # originele DR onaangeroerd

    def test_late_order_on_failed_permanent_dr_creates_plus_correction(self) -> None:
        """failed_permanent telt als 'klaar' -> plus-correctie, geen merge."""
        self._existing_dr("failed_permanent")
        self._order()

        results = generate_daily_revenue(self.tenant, self.target_date)

        assert len(results) == 1
        assert results[0].is_correction is True

    def test_late_order_on_skipped_dr_is_skipped_fail_closed(self) -> None:
        """Onbekende status 'skipped': niets aangemaakt, order blijft ongekoppeld."""
        self._existing_dr("skipped")
        late = self._order()

        results = generate_daily_revenue(self.tenant, self.target_date)

        assert results == []
        late.refresh_from_db()
        assert late.daily_revenue is None
        assert DailyRevenue.objects.filter(tenant=self.tenant, date=self.target_date).count() == 1

    def test_late_order_on_empty_status_dr_is_skipped(self) -> None:
        """Lege string (demo-seed-waarde) telt ook als onbekend -> overslaan."""
        self._existing_dr("")
        late = self._order()

        assert generate_daily_revenue(self.tenant, self.target_date) == []
        late.refresh_from_db()
        assert late.daily_revenue is None

    def test_null_location_late_order_routes_via_lookup(self) -> None:
        """NULL-locatie: de constraint dekt NULL niet; lookup-eerst routeert toch (geen crash)."""
        self._order(pickup_location=None)
        (dr,) = generate_daily_revenue(self.tenant, self.target_date)
        DailyRevenue.objects.filter(pk=dr.pk).update(accounting_sync_status="synced")
        late = self._order(pickup_location=None)

        results = generate_daily_revenue(self.tenant, self.target_date)

        assert len(results) == 1
        assert results[0].is_correction is True
        late.refresh_from_db()
        assert late.daily_revenue_id == results[0].pk
        assert (
            DailyRevenue.objects.filter(
                tenant=self.tenant,
                date=self.target_date,
                location__isnull=True,
                is_correction=False,
            ).count()
            == 1
        )

    @patch("orders.services.daily_revenue._create_daily_revenue")
    def test_race_integrity_error_falls_through_to_route(self, mock_create: object) -> None:
        """Race: create gooit IntegrityError -> herlees -> route (geen crash)."""

        def racing_create(tenant, target_date, location, orders, lines):  # type: ignore[no-untyped-def]
            # Een ander proces won de race: maak de niet-correctie-DR en laat onze create falen.
            DailyRevenue.objects.create(
                tenant=tenant,
                date=target_date,
                location=location,
                order_count=1,
                total_incl_vat=Decimal("7.63"),
                accounting_sync_status="synced",
            )
            raise IntegrityError("unique_daily_revenue_per_day_location")

        mock_create.side_effect = racing_create  # type: ignore[attr-defined]
        late = self._order()

        results = generate_daily_revenue(self.tenant, self.target_date)

        assert len(results) == 1
        assert results[0].is_correction is True  # synced gevonden -> plus-correctie
        late.refresh_from_db()
        assert late.daily_revenue_id == results[0].pk

    def test_already_linked_order_not_reselected(self) -> None:
        """Een al-gekoppelde order wordt nooit opnieuw geselecteerd (geen dubbel)."""
        self._existing_dr("synced")

        results = generate_daily_revenue(self.tenant, self.target_date)

        assert results == []
        assert DailyRevenue.objects.filter(tenant=self.tenant, date=self.target_date).count() == 1

    def test_other_tenant_generate_does_not_touch_this_dr(self) -> None:
        """Lookup binnen tenant: een andere tenant raakt deze synced DR niet aan."""
        dr = self._existing_dr("synced")
        other = Tenant.objects.create(name="Andere Bakker", slug="andere-bakker")

        results = generate_daily_revenue(other, self.target_date)

        assert results == []
        dr.refresh_from_db()
        assert dr.order_count == 1
        assert not DailyRevenue.objects.filter(tenant=other).exists()
