"""Tests for generate_daily_revenue management command."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.utils import timezone

from alerts.models import Alert
from alerts.services import AlertService
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, DailyRevenue, Order, OrderLine, PickupLocation
from products.models import Product


class GenerateDailyRevenueCommandTests(MadeFlowTestCase):
    """Tests for the generate_daily_revenue management command."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )

    def _create_order_on_date(self, target_date: date) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=timezone.make_aware(datetime.combine(target_date, datetime.min.time())),
            pickup_date=target_date,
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
        return order

    def test_generates_for_specific_date(self) -> None:
        """Command genereert dagomzet voor specifieke datum."""
        target = date(2026, 3, 15)
        self._create_order_on_date(target)
        out = StringIO()
        call_command("generate_daily_revenue", "--date", "2026-03-15", stdout=out)
        assert DailyRevenue.objects.filter(tenant=self.tenant, date=target).exists()

    def test_catchup_multiple_days(self) -> None:
        """Inhaalrun: meerdere ontbrekende dagen worden aangevuld (vaste datums).

        De no-arg command-catchup leunt op date.today() (live klok); de
        inhaal-logica zelf zit in generate_daily_revenue_range, die we hier
        deterministisch over een vast venster testen.
        """
        from orders.services.daily_revenue import generate_daily_revenue_range

        base = date(2026, 3, 16)
        for i in range(3):
            self._create_order_on_date(base - timedelta(days=i))
        results = generate_daily_revenue_range(self.tenant, base - timedelta(days=2), base)
        assert len(results) == 3

    def test_dry_run_no_records(self) -> None:
        """Dry-run: geen records aangemaakt."""
        target = date(2026, 3, 15)
        self._create_order_on_date(target)
        out = StringIO()
        call_command("generate_daily_revenue", "--dry-run", "--date", "2026-03-15", stdout=out)
        assert DailyRevenue.objects.count() == 0
        assert "DRY-RUN" in out.getvalue()

    def test_specific_date(self) -> None:
        """--date: alleen specifieke datum."""
        target = date(2026, 3, 15)
        self._create_order_on_date(target)
        out = StringIO()
        call_command("generate_daily_revenue", "--date", "2026-03-15", stdout=out)
        assert DailyRevenue.objects.filter(date=target).exists()

    def test_specific_tenant(self) -> None:
        """--tenant: alleen specifieke tenant."""
        target = date(2026, 3, 15)
        self._create_order_on_date(target)
        out = StringIO()
        call_command(
            "generate_daily_revenue",
            "--tenant",
            self.tenant.slug,
            "--date",
            "2026-03-15",
            stdout=out,
        )
        assert DailyRevenue.objects.filter(tenant=self.tenant).exists()

    @patch("orders.management.commands.generate_daily_revenue.Command._sync_pending")
    def test_sync_called_after_generation(self, mock_sync: object) -> None:
        """Sync wordt aangeroepen na generatie."""
        target = date(2026, 3, 15)
        self._create_order_on_date(target)
        out = StringIO()
        call_command("generate_daily_revenue", "--date", "2026-03-15", stdout=out)
        assert mock_sync.called  # type: ignore[attr-defined]

    @patch("orders.services.accounting_sync.sync_daily_revenue")
    def test_sync_frequency_off_skips_sync(self, mock_sync: object) -> None:
        """sync_frequency='off': geen auto-sync."""
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials={"primary_key": "test"},
            sync_frequency="off",
        )
        target = date(2026, 3, 15)
        self._create_order_on_date(target)
        out = StringIO()
        call_command("generate_daily_revenue", "--date", "2026-03-15", stdout=out)
        assert not mock_sync.called  # type: ignore[attr-defined]


class DailyRevenueAlertTests(MadeFlowTestCase):
    """Tests for dagomzet alerts."""

    def test_alert_on_failed_sync(self) -> None:
        """Alert bij gefaalde syncs."""
        DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 3, 15),
            order_count=5,
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            accounting_sync_status="failed",
        )
        AlertService.create_or_update_daily_revenue_sync_alert(self.tenant)
        alert = Alert.objects.get(tenant=self.tenant, alert_type="daily_revenue_sync_failed")
        assert "mislukt" in alert.title.lower()

    def test_alert_failed_permanent_counts(self) -> None:
        """FAILED_SYNC_STATUSES: ook failed_permanent telt mee (was: los 'failed'-filter)."""
        DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 3, 16),
            order_count=5,
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            accounting_sync_status="failed_permanent",
        )
        AlertService.create_or_update_daily_revenue_sync_alert(self.tenant)
        assert Alert.objects.filter(
            tenant=self.tenant, alert_type="daily_revenue_sync_failed", is_read=False
        ).exists()

    def test_alert_on_pending_corrections(self) -> None:
        """Alert bij pending correcties."""
        DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 3, 15),
            is_correction=True,
            order_count=0,
            total_excl_vat=Decimal("-50.00"),
            total_vat=Decimal("-4.50"),
            total_incl_vat=Decimal("-54.50"),
            accounting_sync_status="pending",
        )
        AlertService.create_or_update_daily_revenue_correction_alert(self.tenant)
        alert = Alert.objects.get(tenant=self.tenant, alert_type="daily_revenue_correction_pending")
        assert "correctie" in alert.title.lower()

    def test_alert_deduplication(self) -> None:
        """Alert deduplicatie: geen dubbele alerts."""
        DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 3, 15),
            order_count=5,
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            accounting_sync_status="failed",
        )
        AlertService.create_or_update_daily_revenue_sync_alert(self.tenant)
        AlertService.create_or_update_daily_revenue_sync_alert(self.tenant)
        assert (
            Alert.objects.filter(
                tenant=self.tenant, alert_type="daily_revenue_sync_failed", is_read=False
            ).count()
            == 1
        )

    def test_alert_dismissed_when_resolved(self) -> None:
        """Alert wordt dismissed wanneer alle syncs geslaagd zijn."""
        dr = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 3, 15),
            order_count=5,
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            accounting_sync_status="failed",
        )
        AlertService.create_or_update_daily_revenue_sync_alert(self.tenant)
        assert Alert.objects.filter(alert_type="daily_revenue_sync_failed", is_read=False).exists()

        # Fix the failed sync
        dr.accounting_sync_status = "synced"
        dr.save(update_fields=["accounting_sync_status"])
        AlertService.create_or_update_daily_revenue_sync_alert(self.tenant)
        assert not Alert.objects.filter(
            alert_type="daily_revenue_sync_failed", is_read=False
        ).exists()
