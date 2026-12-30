"""Tests for dagomzet-generatie service."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import DailyRevenue, Order, OrderLine, PickupLocation
from orders.services.daily_revenue import generate_daily_revenue, generate_daily_revenue_range
from products.models import Product, ProductCategory


class DailyRevenueGenerationTests(MadeFlowTestCase):
    """Tests for generate_daily_revenue()."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij Centrum",
            type="shop",
        )
        self.category = ProductCategory.objects.create(
            tenant=self.tenant,
            name="Brood",
            slug="brood",
            ledger_category="8001",
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Volkoren",
            is_active=True,
            vat_category=self.vat_laag,
        )
        self.product.categories.add(self.category)
        self.target_date = date(2026, 3, 15)

    def _create_order(self, **kwargs: object) -> Order:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "completed",
            "order_date": timezone.make_aware(
                datetime.combine(self.target_date, datetime.min.time())
            ),
            "pickup_date": self.target_date,
            "pickup_location": self.location,
            "total": Decimal("10.00"),
            "total_tax": Decimal("0.90"),
            "payment_method": "mollie",
        }
        defaults.update(kwargs)
        # completed_at = geld-binnen-moment (COMMIT_4). In productie zet de
        # transitie-service het; in tests is order_date een prima proxy. Alleen voor
        # voltooide orders, en niet als een test het expliciet meegeeft (geld-dag-tests).
        if defaults.get("status") == "completed" and "completed_at" not in kwargs:
            defaults["completed_at"] = defaults["order_date"]
        return Order.objects.create(**defaults)

    def _create_order_with_lines(self, **kwargs: object) -> Order:
        order = self._create_order(**kwargs)
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("3.50"),
            total_price=Decimal("7.00"),
            total_tax=Decimal("0.63"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def test_generate_basic(self) -> None:
        """Test generatie: correcte totalen per locatie."""
        self._create_order_with_lines()
        self._create_order_with_lines()
        results = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results) == 1
        dr = results[0]
        assert dr.order_count == 2
        assert dr.total_excl_vat == Decimal("14.00")
        assert dr.total_vat == Decimal("1.26")
        assert dr.total_incl_vat == Decimal("15.26")
        assert dr.location == self.location

    def test_includes_contant_and_pin_orders(self) -> None:
        """Read-side (COMMIT_3): contant/pin-kassaverkopen vallen in de dagomzet.

        Anders zou die omzet stil wegvallen uit het `payment_method__in`-filter.
        """
        self._create_order_with_lines(payment_method="contant")
        self._create_order_with_lines(payment_method="pin")
        results = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results) == 1
        dr = results[0]
        assert dr.order_count == 2
        methods = {b["method"] for b in dr.payment_breakdown}
        assert methods == {"contant", "pin"}

    def test_vat_per_rate_matches_invoice_stream(self) -> None:
        """Dagomzet-btw per tarief == wat de order via de factuurstroom geeft.

        Een B2C-order met 2x 0,61 @ 9%: per regel 0,05 + 0,05 = 0,10, maar per
        tarief over de order 1,22 incl-grondslag -> 0,11. De dagomzet moet 0,11
        geven (zelfde per-tarief-methode als de factuur), niet de per-regel 0,10.
        """
        from orders.services.order_vat import compute_order_totals

        order = self._create_order(total=Decimal("1.33"))
        for _ in range(2):
            OrderLine.objects.create(
                order=order,
                product=self.product,
                quantity=1,
                unit_price=Decimal("0.61"),
                total_price=Decimal("0.61"),
                total_tax=Decimal("0.05"),
                tax_rate=Decimal("0.0900"),
            )

        results = generate_daily_revenue(self.tenant, self.target_date)
        dr = results[0]

        _, expected_vat, _ = compute_order_totals(order)
        self.assertEqual(expected_vat, Decimal("0.11"))  # per tarief, niet 0,10
        self.assertEqual(dr.total_vat, Decimal("0.11"))
        self.assertEqual(dr.total_vat, expected_vat)  # dagomzet == factuurstroom

    def test_no_overlap_with_invoiced_orders(self) -> None:
        """on_account orders zijn uitgesloten."""
        self._create_order_with_lines(payment_method="on_account")
        results = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results) == 0

    def test_no_overlap_with_already_linked_orders(self) -> None:
        """Orders die al aan een dagomzet hangen worden overgeslagen."""
        self._create_order_with_lines()
        results1 = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results1) == 1
        # Tweede aanroep: geen nieuw record
        results2 = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results2) == 0

    def test_shipping_separate_category(self) -> None:
        """Verzendkosten in apart ledger_category '8010'."""
        order = self._create_order_with_lines()
        shipping_product = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            is_active=True,
            vat_category=self.vat_laag,
            is_shipping_fee=True,
        )
        OrderLine.objects.create(
            order=order,
            product=shipping_product,
            quantity=1,
            unit_price=Decimal("5.95"),
            total_price=Decimal("5.95"),
            total_tax=Decimal("0.54"),
            tax_rate=Decimal("0.0900"),
        )
        # Clear the daily_revenue link from the first order
        order.daily_revenue = None
        order.save(update_fields=["daily_revenue"])
        DailyRevenue.objects.all().delete()

        results = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results) == 1
        dr = results[0]
        categories = {c["ledger_category"]: c for c in dr.category_breakdown}
        assert "8001" in categories  # Brood
        assert "8010" in categories  # Verzendkosten
        assert categories["8010"]["category_name"] == "Verzendkosten"

    def test_vat_breakdown(self) -> None:
        """BTW-uitsplitsing met meerdere tarieven."""
        order = self._create_order()
        # 9% line
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.0900"),
        )
        # 21% line (create product with hoog BTW)
        from products.models import VatCategory

        vat_hoog, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="hoog",
            defaults={"name": "BTW Hoog", "rate": Decimal("0.21")},
        )
        product_hoog = Product.objects.create(
            tenant=self.tenant,
            name="Geschenkverpakking",
            is_active=True,
            vat_category=vat_hoog,
        )
        OrderLine.objects.create(
            order=order,
            product=product_hoog,
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00"),
            total_tax=Decimal("1.05"),
            tax_rate=Decimal("0.2100"),
        )
        results = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results) == 1
        dr = results[0]
        rates = {v["rate"] for v in dr.vat_breakdown}
        assert "0.0900" in rates
        assert "0.2100" in rates

    def test_payment_breakdown(self) -> None:
        """Betaalwijze-breakdown."""
        self._create_order_with_lines(payment_method="mollie", total=Decimal("7.63"))
        self._create_order_with_lines(payment_method="cod", total=Decimal("7.63"))
        results = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results) == 1
        dr = results[0]
        methods = {p["method"] for p in dr.payment_breakdown}
        assert "mollie" in methods
        assert "cod" in methods

    def test_pointofsale_omzet_landt_onder_mollie(self) -> None:
        """A4: een aan de balie gepinde cod-afhaal (betaalde pointofsale-Payment) landt
        in de betaalwijze-breakdown onder 'mollie', niet onder 'cod' of 'pin': de
        terminal is Mollie en betaalt uit via de tussenrekening (Payment.method-leidend)."""
        from payments.models import Payment

        order = self._create_order_with_lines(payment_method="cod", total=Decimal("7.63"))
        Payment.objects.create(
            order=order,
            method="pointofsale",
            amount=Decimal("7.63"),
            status="paid",
            paid_at=timezone.now(),
        )
        results = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results) == 1
        methods = {p["method"] for p in results[0].payment_breakdown}
        assert "mollie" in methods
        assert "pin" not in methods
        assert "cod" not in methods

    def test_no_orders_no_record(self) -> None:
        """Dag zonder orders: geen DailyRevenue aanmaken."""
        results = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results) == 0

    def test_order_without_location(self) -> None:
        """Order zonder locatie: location=None groep."""
        self._create_order_with_lines(pickup_location=None, pickup_date=self.target_date)
        results = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results) == 1
        assert results[0].location is None

    def test_multiple_locations(self) -> None:
        """Orders op verschillende locaties: aparte DailyRevenue per locatie."""
        other_loc = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Markt",
            type="market",
        )
        self._create_order_with_lines(pickup_location=self.location)
        self._create_order_with_lines(pickup_location=other_loc)
        results = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results) == 2
        locations = {dr.location for dr in results}
        assert self.location in locations
        assert other_loc in locations

    def test_idempotent(self) -> None:
        """Tweede aanroep voor zelfde dag genereert geen dubbel."""
        self._create_order_with_lines()
        results1 = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results1) == 1
        results2 = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results2) == 0
        assert DailyRevenue.objects.filter(tenant=self.tenant, date=self.target_date).count() == 1

    def test_orders_linked_to_daily_revenue(self) -> None:
        """Orders worden gekoppeld via daily_revenue FK."""
        order = self._create_order_with_lines()
        generate_daily_revenue(self.tenant, self.target_date)
        order.refresh_from_db()
        assert order.daily_revenue is not None
        assert order.daily_revenue.date == self.target_date

    def test_product_without_ledger_category(self) -> None:
        """Product zonder ledger_category: gebruik default '0000'."""
        product_no_cat = Product.objects.create(
            tenant=self.tenant,
            name="Los product",
            is_active=True,
            vat_category=self.vat_laag,
        )
        order = self._create_order()
        OrderLine.objects.create(
            order=order,
            product=product_no_cat,
            quantity=1,
            unit_price=Decimal("2.00"),
            total_price=Decimal("2.00"),
            total_tax=Decimal("0.18"),
            tax_rate=Decimal("0.0900"),
        )
        results = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results) == 1
        categories = {c["ledger_category"] for c in results[0].category_breakdown}
        assert "0000" in categories

    def test_excludes_invoiced_orders(self) -> None:
        """Orders met een factuur worden uitgesloten."""
        from orders.models import Invoice

        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="F-2026-001",
            invoice_date=self.target_date,
            due_date=self.target_date,
            total_excl_vat=Decimal("7.00"),
            total_vat=Decimal("0.63"),
            total_incl_vat=Decimal("7.63"),
        )
        self._create_order_with_lines(invoice=invoice)
        results = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results) == 0

    def test_excludes_non_revenue_statuses(self) -> None:
        """Orders met status 'cancelled' of 'pending' worden uitgesloten."""
        self._create_order_with_lines(status="cancelled")
        self._create_order_with_lines(status="pending")
        results = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results) == 0

    def test_cod_processing_not_in_daily_revenue(self) -> None:
        """Contante (cod) order op 'processing' boekt nog GEEN omzet (niet afgehaald)."""
        order = self._create_order_with_lines(payment_method="cod", status="processing")
        results = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results) == 0
        order.refresh_from_db()
        assert order.daily_revenue is None

    def test_cod_completed_in_daily_revenue(self) -> None:
        """Contante (cod) order op 'completed' (afgehaald/betaald) boekt WEL omzet."""
        order = self._create_order_with_lines(payment_method="cod", status="completed")
        results = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results) == 1
        order.refresh_from_db()
        assert order.daily_revenue is not None

    def test_cod_books_on_completed_day_not_order_day(self) -> None:
        """Geld-binnen-dag: cod besteld op X, voltooid op X+2 -> dagomzet van X+2, niet X."""
        order_day = date(2026, 3, 15)
        completed_day = date(2026, 3, 17)
        self._create_order_with_lines(
            payment_method="cod",
            order_date=timezone.make_aware(datetime.combine(order_day, datetime.min.time())),
            completed_at=timezone.make_aware(datetime.combine(completed_day, datetime.min.time())),
        )
        assert generate_daily_revenue(self.tenant, order_day) == []
        results = generate_daily_revenue(self.tenant, completed_day)
        assert len(results) == 1
        assert results[0].order_count == 1

    def test_contant_books_on_completed_day(self) -> None:
        """Contant (kassa) volgt hetzelfde geld-binnen-dag-pad als cod."""
        order_day = date(2026, 3, 15)
        completed_day = date(2026, 3, 18)
        self._create_order_with_lines(
            payment_method="contant",
            order_date=timezone.make_aware(datetime.combine(order_day, datetime.min.time())),
            completed_at=timezone.make_aware(datetime.combine(completed_day, datetime.min.time())),
        )
        assert generate_daily_revenue(self.tenant, order_day) == []
        assert len(generate_daily_revenue(self.tenant, completed_day)) == 1

    def test_mollie_books_on_order_day_regardless_of_completed_at(self) -> None:
        """Mollie blijft op de besteldag, ook als completed_at op een andere dag valt."""
        order_day = date(2026, 3, 15)
        self._create_order_with_lines(
            payment_method="mollie",
            order_date=timezone.make_aware(datetime.combine(order_day, datetime.min.time())),
            completed_at=timezone.make_aware(
                datetime.combine(date(2026, 3, 20), datetime.min.time())
            ),
        )
        assert len(generate_daily_revenue(self.tenant, order_day)) == 1
        assert generate_daily_revenue(self.tenant, date(2026, 3, 20)) == []

    def test_completed_cod_without_completed_at_never_selected(self) -> None:
        """Geparkeerde historie (cod completed, completed_at NULL) valt nooit in een dagomzet."""
        self._create_order_with_lines(payment_method="cod", completed_at=None)
        assert generate_daily_revenue(self.tenant, self.target_date) == []

    def test_mollie_processing_in_daily_revenue(self) -> None:
        """Mollie-order op 'processing' boekt omzet zoals voorheen (ongewijzigd gedrag)."""
        order = self._create_order_with_lines(payment_method="mollie", status="processing")
        results = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results) == 1
        order.refresh_from_db()
        assert order.daily_revenue is not None

    def test_cod_revert_from_completed_keeps_single_booking(self) -> None:
        """cod completed -> in dagomzet; status terug naar ready_pickup geeft geen dubbel/wees."""
        order = self._create_order_with_lines(payment_method="cod", status="completed")
        generate_daily_revenue(self.tenant, self.target_date)
        order.refresh_from_db()
        dr_id = order.daily_revenue_id
        assert dr_id is not None

        # Status terugzetten: de daily_revenue__isnull-guard voorkomt her-toevoegen.
        order.status = "ready_pickup"
        order.save(update_fields=["status"])
        results = generate_daily_revenue(self.tenant, self.target_date)
        assert results == []
        order.refresh_from_db()
        assert order.daily_revenue_id == dr_id  # nog steeds dezelfde boeking
        assert DailyRevenue.objects.filter(is_correction=False).count() == 1

    def test_filters_on_order_date_not_pickup_date(self) -> None:
        """Dagomzet filtert op order_date, niet pickup_date."""
        # Order met order_date=target_date maar pickup_date in de toekomst
        self._create_order_with_lines(
            order_date=timezone.make_aware(datetime.combine(self.target_date, datetime.min.time())),
            pickup_date=self.target_date + timedelta(days=5),
        )
        results = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results) == 1

    def test_excludes_order_with_different_order_date(self) -> None:
        """Order met pickup_date=target maar order_date op andere dag wordt niet meegenomen."""
        other_date = self.target_date - timedelta(days=3)
        self._create_order_with_lines(
            order_date=timezone.make_aware(datetime.combine(other_date, datetime.min.time())),
            pickup_date=self.target_date,
        )
        results = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results) == 0

    def test_order_without_pickup_date(self) -> None:
        """Order zonder pickup_date komt in dagomzet op basis van order_date."""
        self._create_order_with_lines(
            pickup_date=None,
            pickup_location=None,
        )
        results = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results) == 1


class DailyRevenueRangeTests(MadeFlowTestCase):
    """Tests for generate_daily_revenue_range()."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij Centrum",
            type="shop",
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Volkoren",
            is_active=True,
            vat_category=self.vat_laag,
        )

    def test_range_multiple_days(self) -> None:
        """Inhaalrun: meerdere dagen worden aangevuld."""
        for day_offset in range(3):
            target = date(2026, 3, 15) + timedelta(days=day_offset)
            order = Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                status="completed",
                order_date=timezone.make_aware(datetime.combine(target, datetime.min.time())),
                pickup_date=target,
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

        results = generate_daily_revenue_range(
            self.tenant,
            date(2026, 3, 15),
            date(2026, 3, 17),
        )
        assert len(results) == 3
        assert DailyRevenue.objects.filter(tenant=self.tenant).count() == 3


class DailyRevenueTenantIsolationTests(TwoTenantTestCase):
    """Tests for tenant-isolatie."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij Centrum",
            type="shop",
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Volkoren",
            is_active=True,
            vat_category=self.vat_laag,
        )
        self.target_date = date(2026, 3, 15)

    def test_tenant_isolation(self) -> None:
        """Dagomzet-generatie ziet alleen orders van eigen tenant."""
        # Order voor self.tenant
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

        # Genereer voor other_tenant: geen resultaten
        results = generate_daily_revenue(self.other_tenant, self.target_date)
        assert len(results) == 0

        # Genereer voor self.tenant: wel resultaat
        results = generate_daily_revenue(self.tenant, self.target_date)
        assert len(results) == 1


class VatLabelTests(MadeFlowTestCase):
    """Tests for _vat_label() and _normalize_tax_rate()."""

    def test_vat_label_fraction_009(self) -> None:
        from orders.views.reports_export import _vat_label

        assert _vat_label(Decimal("0.0900")) == "Laag (9%)"

    def test_vat_label_fraction_009_short(self) -> None:
        from orders.views.reports_export import _vat_label

        assert _vat_label(Decimal("0.09")) == "Laag (9%)"

    def test_vat_label_whole_9(self) -> None:
        from orders.views.reports_export import _vat_label

        assert _vat_label(Decimal("9")) == "Laag (9%)"

    def test_vat_label_whole_9_0(self) -> None:
        from orders.views.reports_export import _vat_label

        assert _vat_label(Decimal("9.0")) == "Laag (9%)"

    def test_vat_label_fraction_021(self) -> None:
        from orders.views.reports_export import _vat_label

        assert _vat_label(Decimal("0.21")) == "Hoog (21%)"

    def test_vat_label_whole_21(self) -> None:
        from orders.views.reports_export import _vat_label

        assert _vat_label(Decimal("21")) == "Hoog (21%)"

    def test_vat_label_zero(self) -> None:
        from orders.views.reports_export import _vat_label

        assert _vat_label(Decimal("0")) == "Nultarief"

    def test_vat_label_none(self) -> None:
        from orders.views.reports_export import _vat_label

        assert _vat_label(None) == "Nultarief"

    def test_btw_grootboek_whole_9(self) -> None:
        from orders.services.accounting_csv_export import _get_btw_grootboek

        settings = {
            "grootboek_btw_nul": "1606",
            "grootboek_btw_laag": "1601",
            "grootboek_btw_hoog": "1602",
        }
        assert _get_btw_grootboek("9", settings) == "1601"

    def test_btw_grootboek_whole_21(self) -> None:
        from orders.services.accounting_csv_export import _get_btw_grootboek

        settings = {
            "grootboek_btw_nul": "1606",
            "grootboek_btw_laag": "1601",
            "grootboek_btw_hoog": "1602",
        }
        assert _get_btw_grootboek("21", settings) == "1602"

    def test_btw_grootboek_fraction(self) -> None:
        from orders.services.accounting_csv_export import _get_btw_grootboek

        settings = {
            "grootboek_btw_nul": "1606",
            "grootboek_btw_laag": "1601",
            "grootboek_btw_hoog": "1602",
        }
        assert _get_btw_grootboek("0.0900", settings) == "1601"
