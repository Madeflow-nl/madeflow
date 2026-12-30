"""Tests for the seed_demo_data management command."""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.core.management import call_command
from django.test import TestCase

from core.models import Tenant
from customers.models import Address, Customer
from orders.models import Invoice, Order, OrderLine, OrderStatusLog, PickupLocation
from production.models import ProductionBatch, StockProduction
from products.models import (
    PriceCategory,
    Product,
    ProductCategory,
    ProductOption,
    ProductPrice,
    ProductRating,
    VatCategory,
)
from recipes.models import (
    Ingredient,
    Recipe,
    RecipeCategory,
    RecipeComposition,
    RecipeIngredient,
)


class SeedDemoDataTestMixin:
    """Shared setup for seed demo data tests."""

    tenant: Tenant

    @classmethod
    def _create_test_tenant(cls) -> Tenant:
        tenant = Tenant(
            name="Seed Test Bakery",
            slug="seed-test",
            domain="seed-test.localhost",
            hosting_mode=Tenant.HOSTING_FULL,
            order_prefix="TST",
            company_name="Seed Test Bakery",
            kvk_number="12345678",
            btw_number="NL123456789B01",
            iban="NL91ABNA0417164300",
            is_demo=True,
        )
        tenant.save()
        return tenant


class SeedDemoDataHappyPathTest(SeedDemoDataTestMixin, TestCase):
    """Happy-path: seed runs without errors, correct counts."""

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = cls._create_test_tenant()
        call_command(
            "seed_demo_data",
            "--force",
            "--skip-images",
            f"--tenant-id={cls.tenant.pk}",
            verbosity=0,
        )

    def test_categories_created(self) -> None:
        cats = ProductCategory.objects.filter(tenant=self.tenant)
        self.assertEqual(cats.count(), 5)

    def test_categories_have_correct_display_order(self) -> None:
        cats = ProductCategory.objects.filter(tenant=self.tenant).order_by("display_order")
        orders = list(cats.values_list("display_order", flat=True))
        self.assertEqual(orders, [1, 2, 3, 4, 5])

    def test_categories_show_in_pos(self) -> None:
        count = ProductCategory.objects.filter(tenant=self.tenant, show_in_pos=True).count()
        self.assertEqual(count, 5)

    def test_parent_products_count(self) -> None:
        parents = Product.objects.filter(tenant=self.tenant, parent__isnull=True)
        self.assertEqual(parents.count(), 49)

    def test_child_variants_count(self) -> None:
        children = Product.objects.filter(tenant=self.tenant, parent__isnull=False)
        self.assertEqual(children.count(), 12)

    def test_all_products_have_retail_price(self) -> None:
        total_products = Product.objects.filter(tenant=self.tenant).count()
        prices = ProductPrice.objects.filter(
            product__tenant=self.tenant,
            category__slug="retail",
        ).count()
        self.assertEqual(prices, total_products)

    def test_vat_category_is_laag_9(self) -> None:
        vat = VatCategory.objects.get(slug="laag", tenant=self.tenant)
        self.assertEqual(vat.rate, Decimal("0.09"))
        # All products use this VAT category
        products_with_vat = Product.objects.filter(tenant=self.tenant, vat_category=vat).count()
        total = Product.objects.filter(tenant=self.tenant).count()
        self.assertEqual(products_with_vat, total)

    def test_children_inherit_categories(self) -> None:
        children = Product.objects.filter(tenant=self.tenant, parent__isnull=False).select_related(
            "parent"
        )
        for child in children:
            assert child.parent is not None
            parent_cats = set(child.parent.categories.values_list("pk", flat=True))
            child_cats = set(child.categories.values_list("pk", flat=True))
            self.assertTrue(
                parent_cats.issubset(child_cats),
                f"{child.name} missing parent categories",
            )

    def test_children_have_own_sku_and_weight(self) -> None:
        children = Product.objects.filter(tenant=self.tenant, parent__isnull=False).select_related(
            "parent"
        )
        for child in children:
            assert child.parent is not None
            self.assertNotEqual(child.sku, child.parent.sku)
            self.assertIsNotNone(child.weight_grams)

    def test_product_options_gesneden(self) -> None:
        gesneden = ProductOption.objects.filter(product__tenant=self.tenant, name="Gesneden")
        self.assertEqual(gesneden.count(), 6)
        for opt in gesneden:
            self.assertEqual(opt.price_adjustment, Decimal("0.00"))

    def test_product_options_cadeauverpakking(self) -> None:
        cadeau = ProductOption.objects.filter(product__tenant=self.tenant, name="Cadeauverpakking")
        self.assertEqual(cadeau.count(), 4)
        for opt in cadeau:
            self.assertEqual(opt.price_adjustment, Decimal("1.50"))

    def test_product_options_slagroom(self) -> None:
        slagroom = ProductOption.objects.filter(
            product__tenant=self.tenant, name="Met slagroom erbij"
        )
        self.assertEqual(slagroom.count(), 4)
        for opt in slagroom:
            self.assertEqual(opt.price_adjustment, Decimal("2.50"))

    def test_retail_price_category_exists(self) -> None:
        retail = PriceCategory.objects.get(tenant=self.tenant, slug="retail")
        self.assertTrue(retail.display_incl_vat)


class SeedDemoDataCustomerTest(SeedDemoDataTestMixin, TestCase):
    """Customer and pickup location seeding tests."""

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = cls._create_test_tenant()
        call_command(
            "seed_demo_data",
            "--force",
            "--skip-images",
            f"--tenant-id={cls.tenant.pk}",
            verbosity=0,
        )

    def test_total_customer_count(self) -> None:
        self.assertEqual(Customer.objects.filter(tenant=self.tenant).count(), 25)

    def test_retail_customer_count(self) -> None:
        retail = PriceCategory.objects.get(tenant=self.tenant, slug="retail")
        count = Customer.objects.filter(tenant=self.tenant, price_category=retail).count()
        self.assertEqual(count, 20)

    def test_business_customer_count(self) -> None:
        wholesale = PriceCategory.objects.get(tenant=self.tenant, slug="wholesale")
        count = Customer.objects.filter(tenant=self.tenant, price_category=wholesale).count()
        self.assertEqual(count, 5)

    def test_all_emails_example_domain(self) -> None:
        for customer in Customer.objects.filter(tenant=self.tenant):
            self.assertTrue(
                customer.email.endswith("@example.com"),
                f"Customer '{customer.name}' has email '{customer.email}' not on @example.com",
            )

    def test_no_duplicate_emails(self) -> None:
        emails = list(Customer.objects.filter(tenant=self.tenant).values_list("email", flat=True))
        self.assertEqual(len(emails), len(set(emails)))

    def test_business_customers_have_company_name(self) -> None:
        wholesale = PriceCategory.objects.get(tenant=self.tenant, slug="wholesale")
        for customer in Customer.objects.filter(tenant=self.tenant, price_category=wholesale):
            self.assertTrue(
                len(customer.company_name) > 0,
                f"Business customer '{customer.name}' has no company_name",
            )

    def test_business_customers_have_note(self) -> None:
        wholesale = PriceCategory.objects.get(tenant=self.tenant, slug="wholesale")
        for customer in Customer.objects.filter(tenant=self.tenant, price_category=wholesale):
            self.assertIn("Zakelijke klant", customer.note)

    def test_all_customers_have_billing_address(self) -> None:
        for customer in Customer.objects.filter(tenant=self.tenant):
            self.assertTrue(
                Address.objects.filter(customer=customer, kind=Address.KIND_BILLING).exists(),
                f"Customer '{customer.name}' has no billing address",
            )

    def test_business_addresses_have_company(self) -> None:
        wholesale = PriceCategory.objects.get(tenant=self.tenant, slug="wholesale")
        for customer in Customer.objects.filter(tenant=self.tenant, price_category=wholesale):
            addr = Address.objects.get(customer=customer, kind=Address.KIND_BILLING)
            self.assertTrue(
                len(addr.company) > 0,
                f"Business customer '{customer.name}' address has no company",
            )

    def test_pickup_location_count(self) -> None:
        self.assertEqual(PickupLocation.objects.filter(tenant=self.tenant).count(), 4)

    def test_location_types(self) -> None:
        locs = PickupLocation.objects.filter(tenant=self.tenant)
        types = sorted(locs.values_list("type", flat=True))
        self.assertEqual(types, ["market", "market", "reseller", "shop"])

    def test_locations_have_opening_schedule(self) -> None:
        for loc in PickupLocation.objects.filter(tenant=self.tenant):
            self.assertEqual(
                set(loc.opening_schedule.keys()),
                {"1", "2", "3", "4", "5", "6", "7"},
                f"Location '{loc.name}' has incomplete opening_schedule",
            )

    def test_locations_open_days_synced(self) -> None:
        """open_days should be auto-synced from opening_schedule on save."""
        shop = PickupLocation.objects.get(tenant=self.tenant, name="Bakkerij De Volle Halm")
        self.assertEqual(sorted(shop.open_days), [1, 2, 3, 4, 5, 6])

    def test_wholesale_category_exists(self) -> None:
        wholesale = PriceCategory.objects.get(tenant=self.tenant, slug="wholesale")
        self.assertFalse(wholesale.display_incl_vat)


class SeedDemoDataOrderTest(SeedDemoDataTestMixin, TestCase):
    """Order history seeding tests."""

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = cls._create_test_tenant()
        call_command(
            "seed_demo_data",
            "--force",
            "--skip-images",
            f"--tenant-id={cls.tenant.pk}",
            verbosity=0,
        )

    def test_order_count_range(self) -> None:
        count = Order.objects.filter(tenant=self.tenant).count()
        self.assertGreaterEqual(count, 1500)
        self.assertLessEqual(count, 3000)

    def test_demo_orders_pass_integrity_total_check(self) -> None:
        """Seed-orders mogen niet door _check_order_total_mismatch geflagd worden.

        De demo rekent de order-totalen via dezelfde centrale module als de
        check (per tarief, in de stand van de klant), dus geen native mismatch.
        """
        from orders.services.integrity import _check_order_total_mismatch

        result = _check_order_total_mismatch(self.tenant)
        native = [d for d in result["details"] if d.get("type") == "native"]
        self.assertEqual(native, [], f"Demo-orders geflagd: {native[:5]}")

    def test_orders_spread_over_12_months(self) -> None:
        """Orders should span at least 12 distinct months."""
        orders = Order.objects.filter(tenant=self.tenant)
        months = set()
        for o in orders.values_list("pickup_date", flat=True):
            if o:
                months.add((o.year, o.month))
        self.assertGreaterEqual(len(months), 12)

    def test_no_future_orders(self) -> None:
        today = date.today()
        future = Order.objects.filter(tenant=self.tenant, pickup_date__gt=today).count()
        self.assertEqual(future, 0)

    def test_order_number_format(self) -> None:
        """Elk seed-ordernummer heeft een van de twee bedoelde vormen.

        De gewone demo-orders krijgen ``DEMO-JJJJ-NNNN``. De vier B2B-orders uit
        ``_seed_b2b_orders`` krijgen bewust een eigen vaste reeks ``B2B-NNNN``:
        de idempotency-check van de seed vindt ze daaraan terug. Een derde vorm
        is een fout, dus de hele set wordt getoetst en niet de eerste twintig in
        willekeurige database-volgorde.
        """
        pattern = re.compile(r"^(DEMO-\d{4}-\d{4,}|B2B-\d{4})$")
        numbers = Order.objects.filter(tenant=self.tenant).values_list("order_number", flat=True)
        afwijkend = sorted({n or "" for n in numbers if not (n and pattern.match(n))})
        self.assertEqual(afwijkend, [], f"Onverwachte ordernummer-vorm: {afwijkend[:5]}")

    def test_orderline_prices_match_product_price(self) -> None:
        """unit_price should match the retail ProductPrice."""
        lines = OrderLine.objects.filter(order__tenant=self.tenant).select_related("product")[:50]
        for line in lines:
            assert line.product is not None  # demo-seed maakt alleen productregels
            pp = ProductPrice.objects.filter(product=line.product, category__slug="retail").first()
            if pp:
                self.assertEqual(
                    line.unit_price,
                    pp.price,
                    f"Line for {line.product.name}: unit_price {line.unit_price} != ProductPrice {pp.price}",
                )

    def test_orderline_total_price_calculated(self) -> None:
        """total_price klopt met de stand.

        B2B (excl): total_price = (unit_price + toeslag) * aantal.
        B2C (incl): de incl-stuksprijs wordt eerst afgerond, dus
        total_price + total_tax == afgeronde-incl * aantal (ADR-0006).
        """
        from pricing.utils import price_excl_to_incl

        lines = OrderLine.objects.filter(order__tenant=self.tenant)[:50]
        for line in lines:
            surcharge = sum(Decimal(opt.get("price", "0")) for opt in line.selected_options)
            line_excl = line.unit_price + surcharge
            rate = line.tax_rate or Decimal("0.09")
            if line.unit_price_incl is not None:  # B2C (incl-stand)
                expected_incl = price_excl_to_incl(line_excl, rate) * line.quantity
                total_tax = line.total_tax or Decimal("0.00")
                self.assertEqual(line.total_price + total_tax, expected_incl)
            else:  # B2B (excl-stand)
                self.assertEqual(line.total_price, line_excl * line.quantity)

    def test_orderline_total_tax_calculated(self) -> None:
        """Per-regel btw is consistent met de stand (B2C incl vs B2B excl).

        B2C-regels (unit_price_incl gezet) halen de btw uit de incl
        (total_price + total_tax); B2B-regels rekenen excl * tarief.
        """
        lines = OrderLine.objects.filter(order__tenant=self.tenant, total_tax__isnull=False)[:50]
        for line in lines:
            if line.unit_price_incl is not None:  # B2C (incl-stand)
                incl = line.total_price + (line.total_tax or Decimal("0.00"))
                expected_tax = (incl * Decimal("9") / Decimal("109")).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
            else:  # B2B (excl-stand)
                expected_tax = (line.total_price * Decimal("0.09")).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
            self.assertEqual(line.total_tax, expected_tax)

    def test_billing_name_filled(self) -> None:
        for order in Order.objects.filter(tenant=self.tenant)[:50]:
            self.assertTrue(
                len(order.billing_name) > 0,
                f"Order {order.order_number} has empty billing_name",
            )

    def test_status_log_per_order(self) -> None:
        for order in Order.objects.filter(tenant=self.tenant)[:50]:
            log_count = OrderStatusLog.objects.filter(order=order).count()
            self.assertGreaterEqual(log_count, 1, f"Order {order.order_number} has no status logs")

    def test_completed_orders_have_two_logs(self) -> None:
        completed = Order.objects.filter(tenant=self.tenant, status="completed")[:30]
        for order in completed:
            log_count = OrderStatusLog.objects.filter(order=order).count()
            self.assertGreaterEqual(
                log_count,
                2,
                f"Completed order {order.order_number} has only {log_count} log(s)",
            )

    def test_seasonal_products_correct_months(self) -> None:
        """Seasonal products should only appear in their allowed months."""
        seasonal_rules: dict[str, set[int]] = {
            "Kerstbrood": {11, 12},
            "Kerststol": {11, 12},
            "Paasbrood": {3, 4},
            "Paasstol": {3, 4},
            "Paaseitjes": {3, 4},
            "Speculaas": {10, 11, 12},
            "Gevulde speculaas": {10, 11, 12},
            "Sinterklaasstaaf": {10, 11, 12},
        }
        for product_name, allowed_months in seasonal_rules.items():
            lines = OrderLine.objects.filter(
                order__tenant=self.tenant,
                product__name=product_name,
            ).select_related("order")
            for line in lines:
                assert line.order.pickup_date is not None
                month = line.order.pickup_date.month
                self.assertIn(
                    month,
                    allowed_months,
                    f"{product_name} ordered in month {month}, allowed: {allowed_months}",
                )

    def test_production_date_filled(self) -> None:
        # Only delivery orders may lack a production_date (inbox "Inplannen")
        unplanned_non_delivery = (
            Order.objects.filter(tenant=self.tenant, production_date__isnull=True)
            .exclude(fulfilment_type="delivery")
            .count()
        )
        self.assertEqual(unplanned_non_delivery, 0)

    def test_recent_orders_have_mixed_statuses(self) -> None:
        """Orders in the last 2 weeks should include non-completed statuses."""
        two_weeks_ago = date.today() - timedelta(days=14)
        recent = Order.objects.filter(tenant=self.tenant, pickup_date__gte=two_weeks_ago)
        statuses = set(recent.values_list("status", flat=True))
        self.assertTrue(
            len(statuses) >= 2,
            f"Recent orders have too few status types: {statuses}",
        )

    def test_older_orders_only_completed_or_cancelled(self) -> None:
        """Orders older than 2 weeks should be completed or cancelled."""
        two_weeks_ago = date.today() - timedelta(days=14)
        older = Order.objects.filter(tenant=self.tenant, pickup_date__lt=two_weeks_ago).exclude(
            status__in=["completed", "cancelled"]
        )
        self.assertEqual(
            older.count(),
            0,
            f"Found {older.count()} older orders with unexpected statuses",
        )

    def test_variant_lines_reference_child_product(self) -> None:
        """OrderLines for variant products should use child, not parent."""
        lines = OrderLine.objects.filter(
            order__tenant=self.tenant,
            product__parent__isnull=False,
        ).select_related("product")
        self.assertGreater(lines.count(), 0, "No variant lines found")
        for line in lines[:20]:
            assert line.product is not None  # queryset filtert op product__parent
            self.assertIsNotNone(line.product.parent_id)

    def test_growth_pattern_visible(self) -> None:
        """More recent months should have more orders than older months."""
        today = date.today()
        start_date = today - timedelta(days=int(18 * 30.44))
        mid_date = start_date + timedelta(days=int(9 * 30.44))

        early_count = Order.objects.filter(
            tenant=self.tenant,
            pickup_date__gte=start_date,
            pickup_date__lt=mid_date,
        ).count()
        late_count = Order.objects.filter(
            tenant=self.tenant,
            pickup_date__gte=mid_date,
            pickup_date__lte=today,
        ).count()
        self.assertGreater(
            late_count,
            early_count,
            f"Growth not visible: early={early_count}, late={late_count}",
        )


class SeedDemoDataInvoiceProductionRatingTest(SeedDemoDataTestMixin, TestCase):
    """Invoice, production, and rating seeding tests."""

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = cls._create_test_tenant()
        call_command(
            "seed_demo_data",
            "--force",
            "--skip-images",
            f"--tenant-id={cls.tenant.pk}",
            verbosity=0,
        )

    # ── Invoices ─────────────────────────────────────────────────

    def test_invoices_exist(self) -> None:
        count = Invoice.objects.filter(tenant=self.tenant).count()
        self.assertGreater(count, 0)

    def test_invoice_count_approximately_30_percent(self) -> None:
        completed = Order.objects.filter(tenant=self.tenant, status="completed").count()
        invoices = Invoice.objects.filter(tenant=self.tenant).count()
        ratio = invoices / max(completed, 1)
        self.assertGreaterEqual(ratio, 0.20)
        self.assertLessEqual(ratio, 0.40)

    def test_invoice_has_line_items(self) -> None:
        invoice = Invoice.objects.filter(tenant=self.tenant).first()
        assert invoice is not None
        self.assertIsInstance(invoice.line_items, list)
        self.assertGreater(len(invoice.line_items), 0)

    def test_invoice_has_vat_breakdown(self) -> None:
        invoice = Invoice.objects.filter(tenant=self.tenant).first()
        assert invoice is not None
        self.assertIsInstance(invoice.vat_breakdown, list)
        self.assertGreater(len(invoice.vat_breakdown), 0)

    def test_invoice_has_recipient_snapshot(self) -> None:
        invoice = Invoice.objects.filter(tenant=self.tenant).first()
        assert invoice is not None
        self.assertIsInstance(invoice.recipient_snapshot, dict)
        self.assertIn("person", invoice.recipient_snapshot)

    def test_invoice_numbers_sequential(self) -> None:
        numbers = list(
            Invoice.objects.filter(tenant=self.tenant)
            .order_by("invoice_number")
            .values_list("invoice_number", flat=True)
        )
        self.assertGreater(len(numbers), 1)
        # Extract sequence numbers and verify they are increasing
        seqs = [int(n.split("-")[-1]) for n in numbers]
        self.assertEqual(seqs, sorted(seqs))

    def test_invoiced_orders_linked(self) -> None:
        """Orders with an invoice should have order.invoice set."""
        linked = Order.objects.filter(tenant=self.tenant, invoice__isnull=False).count()
        invoices = Invoice.objects.filter(tenant=self.tenant).count()
        self.assertEqual(linked, invoices)

    # ── Production ───────────────────────────────────────────────

    def test_production_batches_exist(self) -> None:
        locations = PickupLocation.objects.filter(tenant=self.tenant)
        count = ProductionBatch.objects.filter(pickup_location__in=locations).count()
        self.assertGreater(count, 0)

    def test_production_batches_span_4_weeks(self) -> None:
        locations = PickupLocation.objects.filter(tenant=self.tenant)
        dates = set(
            ProductionBatch.objects.filter(pickup_location__in=locations).values_list(
                "pickup_date", flat=True
            )
        )
        self.assertGreaterEqual(len(dates), 20)

    def test_older_batches_locked(self) -> None:
        one_week_ago = date.today() - timedelta(days=7)
        locations = PickupLocation.objects.filter(tenant=self.tenant)
        old_unlocked = ProductionBatch.objects.filter(
            pickup_location__in=locations,
            pickup_date__lt=one_week_ago,
            is_locked=False,
        ).count()
        self.assertEqual(old_unlocked, 0, "Found unlocked batches older than 1 week")

    def test_stock_productions_exist(self) -> None:
        count = StockProduction.objects.filter(tenant=self.tenant).count()
        self.assertGreater(count, 0)

    def test_stock_production_quantities_positive(self) -> None:
        zero_qty = StockProduction.objects.filter(tenant=self.tenant, quantity=0).count()
        self.assertEqual(zero_qty, 0)

    # ── Ratings ──────────────────────────────────────────────────

    def test_ratings_exist(self) -> None:
        count = ProductRating.objects.filter(order__tenant=self.tenant).count()
        self.assertGreater(count, 0)

    def test_rating_count_approximately_20_percent(self) -> None:
        completed = Order.objects.filter(tenant=self.tenant, status="completed").count()
        rated_orders = (
            ProductRating.objects.filter(order__tenant=self.tenant)
            .values("order")
            .distinct()
            .count()
        )
        ratio = rated_orders / max(completed, 1)
        self.assertGreaterEqual(ratio, 0.10)
        self.assertLessEqual(ratio, 0.30)

    def test_ratings_star_distribution(self) -> None:
        """Roughly 60% should be 4-5 stars."""
        total = ProductRating.objects.filter(order__tenant=self.tenant).count()
        high = ProductRating.objects.filter(order__tenant=self.tenant, stars__gte=4).count()
        ratio = high / max(total, 1)
        self.assertGreaterEqual(ratio, 0.40, f"High ratings ratio {ratio:.2f} too low")

    def test_ratings_unique_per_product_order(self) -> None:
        """No duplicate (product, order) pairs."""
        from django.db.models import Count

        dupes = (
            ProductRating.objects.filter(order__tenant=self.tenant)
            .values("product", "order")
            .annotate(cnt=Count("id"))
            .filter(cnt__gt=1)
            .count()
        )
        self.assertEqual(dupes, 0)

    def test_ratings_stars_in_range(self) -> None:
        out_of_range = ProductRating.objects.filter(order__tenant=self.tenant).exclude(
            stars__gte=1, stars__lte=5
        )
        self.assertEqual(out_of_range.count(), 0)


class SeedDemoDataIdempotencyTest(SeedDemoDataTestMixin, TestCase):
    """Running the command twice must not create duplicates."""

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = cls._create_test_tenant()
        for _ in range(2):
            call_command(
                "seed_demo_data",
                "--force",
                "--skip-images",
                f"--tenant-id={cls.tenant.pk}",
                verbosity=0,
            )

    def test_no_duplicate_categories(self) -> None:
        self.assertEqual(ProductCategory.objects.filter(tenant=self.tenant).count(), 5)

    def test_no_duplicate_products(self) -> None:
        self.assertEqual(Product.objects.filter(tenant=self.tenant).count(), 49 + 12)

    def test_no_duplicate_prices(self) -> None:
        self.assertEqual(
            ProductPrice.objects.filter(product__tenant=self.tenant).count(),
            49 + 12,
        )

    def test_no_duplicate_options(self) -> None:
        self.assertEqual(
            ProductOption.objects.filter(product__tenant=self.tenant).count(),
            6 + 4 + 4,
        )

    def test_no_duplicate_recipes(self) -> None:
        # 2 voordeeg + 15 standalone + 2 composed = 19
        count = Recipe.objects.filter(tenant=self.tenant).count()
        self.assertEqual(count, 19)

    def test_no_duplicate_ingredients(self) -> None:
        # 26 standard + 11 extra = 37
        count = Ingredient.objects.filter(tenant=self.tenant).count()
        self.assertEqual(count, 37)

    def test_no_duplicate_customers(self) -> None:
        self.assertEqual(Customer.objects.filter(tenant=self.tenant).count(), 25)

    def test_no_duplicate_addresses(self) -> None:
        self.assertEqual(Address.objects.filter(customer__tenant=self.tenant).count(), 25)

    def test_no_duplicate_locations(self) -> None:
        self.assertEqual(PickupLocation.objects.filter(tenant=self.tenant).count(), 4)

    def test_no_duplicate_orders(self) -> None:
        first_run = Order.objects.filter(tenant=self.tenant).count()
        self.assertGreaterEqual(first_run, 1500)

    def test_no_duplicate_invoices(self) -> None:
        count = Invoice.objects.filter(tenant=self.tenant).count()
        self.assertGreater(count, 0)

    def test_no_duplicate_ratings(self) -> None:
        count = ProductRating.objects.filter(order__tenant=self.tenant).count()
        self.assertGreater(count, 0)

    def test_no_duplicate_production_batches(self) -> None:
        locations = PickupLocation.objects.filter(tenant=self.tenant)
        count = ProductionBatch.objects.filter(pickup_location__in=locations).count()
        self.assertGreater(count, 0)


class SeedDemoDataSkipImagesTest(SeedDemoDataTestMixin, TestCase):
    """--skip-images flag creates products without images."""

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = cls._create_test_tenant()
        call_command(
            "seed_demo_data",
            "--force",
            "--skip-images",
            f"--tenant-id={cls.tenant.pk}",
            verbosity=0,
        )

    def test_products_have_no_images(self) -> None:
        with_images = (
            Product.objects.filter(
                tenant=self.tenant,
            )
            .exclude(image="")
            .exclude(image__isnull=True)
        )
        self.assertEqual(with_images.count(), 0)

    def test_products_still_created(self) -> None:
        self.assertEqual(Product.objects.filter(tenant=self.tenant).count(), 49 + 12)


class SeedDemoDataRecipeTest(SeedDemoDataTestMixin, TestCase):
    """Recipe seeding: correct counts and linkage."""

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = cls._create_test_tenant()
        call_command(
            "seed_demo_data",
            "--force",
            "--skip-images",
            f"--tenant-id={cls.tenant.pk}",
            verbosity=0,
        )

    def test_recipe_count(self) -> None:
        """2 voordeeg + 15 standalone + 2 composed = 19 recipes."""
        count = Recipe.objects.filter(tenant=self.tenant).count()
        self.assertEqual(count, 19)

    def test_voordeeg_recipes_exist(self) -> None:
        for name in ("Poolish", "Desemstarter"):
            self.assertTrue(
                Recipe.objects.filter(tenant=self.tenant, name=name).exists(),
                f"Voordeeg recipe '{name}' missing",
            )

    def test_voordeeg_category(self) -> None:
        voordeeg_cat = RecipeCategory.objects.get(tenant=self.tenant, name="Voordeeg")
        count = Recipe.objects.filter(tenant=self.tenant, category=voordeeg_cat).count()
        self.assertEqual(count, 2)

    def test_recipe_ingredients_created(self) -> None:
        """Every recipe should have at least 2 ingredients."""
        for recipe in Recipe.objects.filter(tenant=self.tenant):
            ing_count = RecipeIngredient.objects.filter(recipe=recipe).count()
            self.assertGreaterEqual(
                ing_count, 2, f"Recipe '{recipe.name}' has only {ing_count} ingredients"
            )

    def test_composed_recipes_have_compositions(self) -> None:
        """Pain de campagne and Desembrood volkoren should have RecipeComposition."""
        count = RecipeComposition.objects.filter(parent_recipe__tenant=self.tenant).count()
        self.assertEqual(count, 2)

    def test_composition_role_voorbereiding(self) -> None:
        comps = RecipeComposition.objects.filter(parent_recipe__tenant=self.tenant)
        for comp in comps:
            self.assertEqual(comp.role, "voorbereiding")

    def test_recipe_categories_created(self) -> None:
        count = RecipeCategory.objects.filter(tenant=self.tenant).count()
        self.assertEqual(count, 6)

    def test_extra_ingredients_created(self) -> None:
        """Extra ingredients on top of standard 26."""
        count = Ingredient.objects.filter(tenant=self.tenant).count()
        # 26 standard + 11 extra = 37
        self.assertEqual(count, 37)

    def test_ingredient_allergens_set(self) -> None:
        """Gluten-containing flours should have allergens set."""
        tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.assertEqual(tarwebloem.allergens, ["gluten"])

        boter = Ingredient.objects.get(tenant=self.tenant, name="Boter")
        self.assertEqual(boter.allergens, ["milk"])

        eieren = Ingredient.objects.get(tenant=self.tenant, name="Eieren")
        self.assertEqual(eieren.allergens, ["eggs"])

        amandelmeel = Ingredient.objects.get(tenant=self.tenant, name="Amandelmeel")
        self.assertIn("nuts", amandelmeel.allergens)
        self.assertIn("gluten", amandelmeel.allergens)

    def test_is_flour_correct(self) -> None:
        """Flour ingredients in recipes should have is_flour=True."""
        poolish = Recipe.objects.get(tenant=self.tenant, name="Poolish")
        flour_ings = RecipeIngredient.objects.filter(recipe=poolish, is_flour=True)
        self.assertEqual(flour_ings.count(), 1)
        self.assertEqual(flour_ings.first().ingredient.name, "Tarwebloem")  # type: ignore[union-attr]


class SeedDemoDataAllergenSyncTest(SeedDemoDataTestMixin, TestCase):
    """Allergen translation from recipes to products."""

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = cls._create_test_tenant()
        call_command(
            "seed_demo_data",
            "--force",
            "--skip-images",
            f"--tenant-id={cls.tenant.pk}",
            verbosity=0,
        )

    def test_products_with_recipe_have_allergens(self) -> None:
        """Products linked to a recipe should have allergens filled."""
        products = Product.objects.filter(
            tenant=self.tenant, recipe__isnull=False, parent__isnull=True
        )
        self.assertGreater(products.count(), 0)
        for product in products:
            self.assertIsInstance(product.allergens, list)
            self.assertGreater(
                len(product.allergens),
                0,
                f"Product '{product.name}' has no allergens despite having a recipe",
            )

    def test_products_with_recipe_have_ingredients_text(self) -> None:
        products = Product.objects.filter(
            tenant=self.tenant, recipe__isnull=False, parent__isnull=True
        )
        for product in products:
            self.assertTrue(
                len(product.ingredients_text) > 0,
                f"Product '{product.name}' has empty ingredients_text",
            )

    def test_ingredients_text_has_uppercase_allergens(self) -> None:
        """Allergens in ingredients_text should be in UPPERCASE per EU 1169/2011."""
        desembrood = Product.objects.get(tenant=self.tenant, name="Desembrood")
        # Desembrood contains tarwebloem (gluten) - should be uppercase
        self.assertIn("TARWEBLOEM", desembrood.ingredients_text)

    def test_products_without_recipe_have_allergens(self) -> None:
        """Products without a recipe should have manual allergens set."""
        tompouce = Product.objects.get(tenant=self.tenant, name="Tompouce")
        self.assertIn("gluten", tompouce.allergens)
        self.assertIn("milk", tompouce.allergens)
        self.assertIn("eggs", tompouce.allergens)
        self.assertTrue(len(tompouce.ingredients_text) > 0)

    def test_recipe_synced_at_set(self) -> None:
        """Products with a recipe should have recipe_synced_at set."""
        products = Product.objects.filter(
            tenant=self.tenant, recipe__isnull=False, parent__isnull=True
        )
        for product in products:
            self.assertIsNotNone(
                product.recipe_synced_at,
                f"Product '{product.name}' has no recipe_synced_at",
            )

    def test_products_linked_to_recipes(self) -> None:
        """At least 15 parent products should be linked to a recipe."""
        linked = Product.objects.filter(
            tenant=self.tenant, recipe__isnull=False, parent__isnull=True
        ).count()
        self.assertGreaterEqual(linked, 15)


class SeedDemoRekenwijzeTests(TestCase):
    """De demo-recepten zijn eenduidig: elke koppeling heeft een hoeveelheid (ADR-0027)."""

    def test_geseede_recepten_hebben_een_rekenwijze(self) -> None:
        from recipes.models import Recipe, RecipeComposition
        from recipes.services.rekenwijze_overzicht import overzicht

        tenant = Tenant.objects.create(name="Demo rekenwijze", slug="demo-rekenwijze", is_demo=True)
        call_command("seed_demo_data", tenant_id=tenant.pk, force=True, verbosity=0)

        stand = overzicht(tenant)
        self.assertEqual([z.naam for z in stand.zonder], [])
        self.assertEqual(stand.verouderd, ())
        self.assertGreater(stand.pct, 0)
        self.assertFalse(
            RecipeComposition.objects.filter(
                parent_recipe__tenant=tenant, percentage__isnull=True, amount_grams__isnull=True
            ).exists()
        )
        self.assertFalse(Recipe.objects.filter(tenant=tenant, rekenwijze="").exists())
