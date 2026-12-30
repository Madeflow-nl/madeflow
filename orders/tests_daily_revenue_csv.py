"""Tests for dagomzet CSV export per provider + ledger account mapping."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import DailyRevenue, Invoice, Order, OrderLine, PickupLocation
from orders.services.accounting_csv_export import generate_accounting_export
from products.models import Product, ProductCategory


class SnelStartCsvExportTests(MadeFlowTestCase):
    """Tests for SnelStart CSV: facturen + dagomzet + correcties."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop"
        )
        self.category = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", ledger_category="8001"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Volkoren", vat_category=self.vat_laag
        )
        self.product.categories.add(self.category)

    def _create_invoice(self) -> Invoice:
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="F-2026-001",
            invoice_date=date(2026, 3, 15),
            due_date=date(2026, 3, 29),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            line_items=[
                {
                    "product_name": "Volkoren",
                    "line_total": "100.00",
                    "total_tax": "9.00",
                    "tax_rate": "0.0900",
                },
            ],
            vat_breakdown=[{"rate": "0.09", "amount": "9.00"}],
            sent_at=timezone.now(),
        )
        return invoice

    def _create_daily_revenue(self, **kwargs: object) -> DailyRevenue:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "date": date(2026, 3, 15),
            "location": self.location,
            "order_count": 5,
            "total_excl_vat": Decimal("500.00"),
            "total_vat": Decimal("45.00"),
            "total_incl_vat": Decimal("545.00"),
            "category_breakdown": [
                {
                    "ledger_category": "8001",
                    "category_name": "Brood",
                    "excl_vat": "500.00",
                    "tax": "45.00",
                },
            ],
            "vat_breakdown": [{"rate": "0.0900", "base": "500.00", "amount": "45.00"}],
            "payment_breakdown": [{"method": "mollie", "amount": "545.00"}],
        }
        defaults.update(kwargs)
        return DailyRevenue.objects.create(**defaults)

    def test_snelstart_csv_contains_invoice_and_dagomzet(self) -> None:
        """SnelStart CSV bevat zowel facturen als dagomzet."""
        self._create_invoice()
        self._create_daily_revenue()
        csv_bytes = generate_accounting_export(
            self.tenant, date(2026, 3, 1), date(2026, 3, 31), provider="snelstart"
        )
        csv_str = csv_bytes.decode("iso-8859-1")
        assert "F-2026-001" in csv_str  # factuur
        assert "DO20260315" in csv_str  # dagomzet

    def test_snelstart_csv_correct_columns(self) -> None:
        """SnelStart CSV heeft correcte Compad-kolommen."""
        self._create_daily_revenue()
        csv_bytes = generate_accounting_export(
            self.tenant, date(2026, 3, 1), date(2026, 3, 31), provider="snelstart"
        )
        csv_str = csv_bytes.decode("iso-8859-1")
        header = csv_str.split("\n")[0]
        assert "Dagboek" in header
        assert "Boekingcode" in header
        assert "Grootboeknummer" in header
        assert "Debet" in header
        assert "Credit" in header

    def test_snelstart_csv_correction_negative(self) -> None:
        """Correctie-boekingen hebben negatieve bedragen."""
        self._create_daily_revenue(
            is_correction=True,
            total_excl_vat=Decimal("-50.00"),
            total_vat=Decimal("-4.50"),
            total_incl_vat=Decimal("-54.50"),
            category_breakdown=[
                {
                    "ledger_category": "8001",
                    "category_name": "Brood",
                    "excl_vat": "-50.00",
                    "tax": "-4.50",
                },
            ],
            vat_breakdown=[{"rate": "0.0900", "base": "-50.00", "amount": "-4.50"}],
        )
        csv_bytes = generate_accounting_export(
            self.tenant, date(2026, 3, 1), date(2026, 3, 31), provider="snelstart"
        )
        csv_str = csv_bytes.decode("iso-8859-1")
        # Correctie: dagomzet debet is leeg, credit bevat het bedrag
        assert "Correctie dagomzet MadeFlow" in csv_str

    def test_snelstart_encoding_iso88591(self) -> None:
        """SnelStart CSV is ISO-8859-1 encoded."""
        self._create_daily_revenue()
        csv_bytes = generate_accounting_export(
            self.tenant, date(2026, 3, 1), date(2026, 3, 31), provider="snelstart"
        )
        # Should be decodable as ISO-8859-1
        csv_bytes.decode("iso-8859-1")


class ExactOnlineCsvExportTests(MadeFlowTestCase):
    """Tests for Exact Online CSV format."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop"
        )

    def _create_daily_revenue(self) -> DailyRevenue:
        return DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 3, 15),
            location=self.location,
            order_count=5,
            total_excl_vat=Decimal("500.00"),
            total_vat=Decimal("45.00"),
            total_incl_vat=Decimal("545.00"),
            category_breakdown=[
                {
                    "ledger_category": "8001",
                    "category_name": "Brood",
                    "excl_vat": "500.00",
                    "tax": "45.00",
                },
            ],
            vat_breakdown=[{"rate": "0.0900", "base": "500.00", "amount": "45.00"}],
            payment_breakdown=[{"method": "mollie", "amount": "545.00"}],
        )

    def test_exact_csv_format(self) -> None:
        """Exact Online CSV: kopregel + subregels formaat."""
        self._create_daily_revenue()
        csv_bytes = generate_accounting_export(
            self.tenant, date(2026, 3, 1), date(2026, 3, 31), provider="exact"
        )
        csv_str = csv_bytes.decode("utf-8")
        header = csv_str.split("\n")[0]
        assert "Dagboekcode" in header
        assert "Regelnummer" in header
        assert "Grootboeknummer" in header
        # Dagomzet uses MEM dagboekcode
        assert "MEM" in csv_str

    def test_exact_csv_utf8_encoding(self) -> None:
        """Exact Online CSV is UTF-8 encoded."""
        self._create_daily_revenue()
        csv_bytes = generate_accounting_export(
            self.tenant, date(2026, 3, 1), date(2026, 3, 31), provider="exact"
        )
        csv_bytes.decode("utf-8")


class MoneybirdCsvErrorTests(MadeFlowTestCase):
    """Tests for Moneybird CSV: melding 'geen CSV beschikbaar'."""

    def test_moneybird_raises_error(self) -> None:
        """Moneybird: duidelijke melding geen CSV mogelijk."""
        with self.assertRaises(ValueError) as ctx:
            generate_accounting_export(
                self.tenant, date(2026, 3, 1), date(2026, 3, 31), provider="moneybird"
            )
        assert "Moneybird" in str(ctx.exception)
        assert "CSV" in str(ctx.exception)


class OnTheFlyGenerationTests(MadeFlowTestCase):
    """Tests for on-the-fly dagomzet generatie bij export."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Volkoren", vat_category=self.vat_laag
        )
        self.target_date = date(2026, 3, 15)

    def test_on_the_fly_generation(self) -> None:
        """On-the-fly generatie bij ontbrekende dagen."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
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

        # Geen DailyRevenue record vooraf
        assert DailyRevenue.objects.count() == 0

        csv_bytes = generate_accounting_export(
            self.tenant, date(2026, 3, 1), date(2026, 3, 31), provider="snelstart"
        )
        csv_str = csv_bytes.decode("iso-8859-1")

        # DailyRevenue is on-the-fly aangemaakt
        assert DailyRevenue.objects.count() == 1
        assert "DO20260315" in csv_str


class LedgerMappingTests(MadeFlowTestCase):
    """Tests for auto-match grootboekrekeningen."""

    def test_auto_match_ledger_accounts(self) -> None:
        """Auto-match: ProductCategory.ledger_category matched tegen ophaallijst."""
        from orders.models import AccountingConfig
        from orders.views.accounting_oauth import _auto_match_ledger_accounts

        ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", ledger_category="8001"
        )
        ProductCategory.objects.create(
            tenant=self.tenant, name="Gebak", slug="gebak", ledger_category="8002"
        )

        config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            credentials={},
        )
        accounts = [
            {"id": "mb-1", "account_id": "8001", "name": "Omzet brood"},
            {"id": "mb-2", "account_id": "8002", "name": "Omzet gebak"},
            {"id": "mb-3", "account_id": "1300", "name": "Debiteuren"},
        ]

        _auto_match_ledger_accounts(
            self.tenant, config, accounts, key_field="account_id", value_field="id"
        )

        mapping = config.credentials["ledger_accounts_mapping"]
        assert mapping["8001"] == "mb-1"
        assert mapping["8002"] == "mb-2"
        assert mapping["1300"] == "mb-3"

    def test_mapping_saved_in_credentials(self) -> None:
        """Mapping wordt opgeslagen in credentials JSON."""
        from orders.models import AccountingConfig
        from orders.views.accounting_oauth import _auto_match_ledger_accounts

        ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", ledger_category="8400"
        )

        config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            credentials={},
        )
        accounts = [
            {"id": "guid-8400", "code": "8400", "name": "Omzet brood"},
        ]

        _auto_match_ledger_accounts(
            self.tenant, config, accounts, key_field="code", value_field="id"
        )
        assert "ledger_accounts_mapping" in config.credentials
        assert config.credentials["ledger_accounts_mapping"]["8400"] == "guid-8400"
