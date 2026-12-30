"""Tests for rapportage-integratie: sync, boekhoudexport, boekhouding API."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import (
    AccountingConfig,
    DailyRevenue,
    Invoice,
    Order,
    OrderLine,
    PickupLocation,
)
from orders.services.daily_revenue import generate_daily_revenue
from products.models import Product


class SyncEndpointTests(MadeFlowTestCase):
    """Tests for sync endpoint triggering both facturen and dagomzet."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials={"primary_key": "test"},
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )

    @patch("orders.services.accounting_sync.sync_daily_revenue")
    @patch("orders.services.accounting_sync.sync_invoice")
    def test_sync_triggers_both_streams(self, mock_inv: object, mock_dr: object) -> None:
        """Sync endpoint triggert zowel facturen als dagomzet."""
        # Create invoice
        Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="F-2026-001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            sent_at=timezone.now(),
            accounting_sync_status="pending",
        )

        # Create order for dagomzet on-the-fly generation
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=timezone.now(),
            pickup_date=date.today(),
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

        response = self.client.post(
            "/orders/rapportage/sync/",
            {"period": "day", "offset": "0"},
        )
        assert response.status_code == 200
        data = response.json()
        assert "stats" in data
        assert "dr_stats" in data


class BoekhoudExportTests(MadeFlowTestCase):
    """Tests for boekhoudexport endpoint."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_export_format = "snelstart"
        self.tenant.save(update_fields=["accounting_export_format"])

    def test_boekhoudexport_returns_csv(self) -> None:
        """Boekhoudexport endpoint returns CSV."""
        DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date.today(),
            order_count=5,
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            category_breakdown=[
                {
                    "ledger_category": "8001",
                    "category_name": "Brood",
                    "excl_vat": "100.00",
                    "tax": "9.00",
                },
            ],
            vat_breakdown=[{"rate": "0.0900", "base": "100.00", "amount": "9.00"}],
        )
        response = self.client.get(
            "/orders/rapportage/export/boekhouding/",
            {"period": "day", "offset": "0"},
        )
        assert response.status_code == 200
        assert "text/csv" in response["Content-Type"]

    def test_moneybird_returns_error(self) -> None:
        """Moneybird: geen CSV download optie."""
        self.tenant.accounting_enabled = True
        self.tenant.accounting_export_format = "moneybird"
        self.tenant.save(update_fields=["accounting_enabled", "accounting_export_format"])
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={"access_token": "test", "administration_id": "123"},
        )
        response = self.client.get(
            "/orders/rapportage/export/boekhouding/",
            {"period": "day", "offset": "0"},
        )
        assert response.status_code == 400


class BoekhoudingApiTests(MadeFlowTestCase):
    """Tests for boekhouding API: correcte data per dag."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop"
        )

    def test_boekhouding_api_returns_data(self) -> None:
        """Boekhouding API geeft correcte data per dag."""
        DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date.today(),
            location=self.location,
            order_count=5,
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            accounting_sync_status="synced",
        )
        response = self.client.get(
            "/orders/rapportage/api/boekhouding/",
            {"period": "day", "offset": "0"},
        )
        assert response.status_code == 200
        data = response.json()
        assert len(data["daily_revenues"]) == 1
        assert data["daily_revenues"][0]["sync_status"] == "synced"
        assert "invoice_summary" in data

    def test_boekhouding_api_corrections_visible(self) -> None:
        """Correcties zichtbaar in boekhouding tab."""
        DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date.today(),
            location=self.location,
            is_correction=True,
            order_count=0,
            total_excl_vat=Decimal("-50.00"),
            total_vat=Decimal("-4.50"),
            total_incl_vat=Decimal("-54.50"),
            accounting_sync_status="pending",
        )
        response = self.client.get(
            "/orders/rapportage/api/boekhouding/",
            {"period": "day", "offset": "0"},
        )
        data = response.json()
        corrections = [dr for dr in data["daily_revenues"] if dr["is_correction"]]
        assert len(corrections) == 1


class SyncOldPeriodVangnetTests(FrozenTimeMixin, MadeFlowTestCase):
    """Handmatige sync over een al-geboekte dag crasht niet meer (vastloper-vangnet).

    Het exacte Sentry-scenario via de echte view: een synced dagomzet + een
    na-komende order op dezelfde dag -> plus-correctie i.p.v. IntegrityError.
    FrozenTimeMixin bevriest timezone.localdate(), waarop _get_date_range steunt.
    """

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials={"primary_key": "test"},
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )

    def _order(self) -> Order:
        # Gisteren: de sync-knop maakt nooit een dagomzet voor vandaag (koude blik 27 sep).
        yesterday = timezone.now() - timedelta(days=1)
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=yesterday,
            completed_at=yesterday,
            pickup_date=yesterday.date(),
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

    @patch("orders.services.accounting_sync.sync_daily_revenue")
    @patch("orders.services.accounting_sync.sync_invoice")
    def test_sync_over_synced_day_creates_plus_correction_no_crash(
        self, mock_inv: object, mock_dr: object
    ) -> None:
        # Bestaande, al-gesyncte dagomzet op de bevroren dag.
        self._order()
        (dr,) = generate_daily_revenue(self.tenant, timezone.localdate() - timedelta(days=1))
        DailyRevenue.objects.filter(pk=dr.pk).update(accounting_sync_status="synced")
        # Na-komende order op dezelfde dag.
        self._order()

        response = self.client.post(
            "/orders/rapportage/sync/",
            {"period": "day", "offset": "-1"},
        )

        assert response.status_code == 200  # geen 500/IntegrityError
        assert DailyRevenue.objects.filter(tenant=self.tenant, is_correction=True).count() == 1
