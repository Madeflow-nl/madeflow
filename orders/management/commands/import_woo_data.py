"""Import WooCommerce customer and order data from CSV exports.

Imports customers, creates inactive/archived products, and creates
completed orders with line items. Designed for one-time migration from
WooCommerce to MadeFlow, idempotent on email (customers) and
import_reference (orders).
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from core.logging import get_logger
from core.models import Tenant
from customers.models import Address, Customer
from orders.models import Order, OrderLine
from products.models import Product

logger = get_logger(__name__)

# WooCommerce payment method -> platform payment method
PAYMENT_METHOD_MAP: dict[str, str] = {
    "cod": "cod",
    "woocommerce_payments_ideal": "mollie",
    "bacs": "cod",  # NOT on_account — prevents generate_invoices from picking these up
}
DEFAULT_PAYMENT_METHOD = "not_paid"

# Maximum number of line_item columns to scan in orders CSV
MAX_LINE_ITEMS = 20


@dataclass
class ImportStats:
    """Track import results for summary output."""

    customers_created: int = 0
    customers_skipped: int = 0
    guest_customers_created: int = 0
    products_created: int = 0
    products_skipped: int = 0
    orders_created: int = 0
    orders_skipped: int = 0
    lines_created: int = 0
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _read_csv(path: str) -> list[dict[str, str]]:
    """Read a CSV file, handling UTF-8 BOM."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _parse_decimal(value: str, default: Decimal = Decimal("0.00")) -> Decimal:
    """Safely parse a string to Decimal."""
    if not value or not value.strip():
        return default
    try:
        return Decimal(value.strip())
    except InvalidOperation:
        return default


def _parse_line_item(raw: str) -> dict[str, str]:
    """Parse a pipe-separated WooCommerce line item string.

    Format: name:Brood|product_id:263|sku:0001|quantity:1|total:4.13|...
    Uses partition(':') so tax_data JSON (which contains colons) is preserved.
    """
    data: dict[str, str] = {}
    for part in raw.split("|"):
        key, _, value = part.partition(":")
        if key:
            data[key.strip()] = value.strip()
    return data


def _map_payment_method(woo_method: str) -> str:
    """Map WooCommerce payment method slug to platform equivalent."""
    return PAYMENT_METHOD_MAP.get(woo_method.strip(), DEFAULT_PAYMENT_METHOD)


def _build_customer_name(first_name: str, last_name: str) -> str:
    """Combine first and last name into a single name string."""
    return f"{first_name} {last_name}".strip()


def _get_or_create_customer(
    tenant: Tenant,
    email: str,
    name: str,
    phone: str,
    company_name: str,
    customer_cache: dict[str, Customer],
) -> Customer | None:
    """Get existing or create new customer, deduplicating on lowercase email.

    Returns None if email is empty (caller must skip the row).
    """
    if not email:
        return None

    cache_key = email.lower()
    if cache_key in customer_cache:
        return customer_cache[cache_key]

    # Check DB (handles customers from previous runs)
    existing: Customer | None = Customer.objects.filter(tenant=tenant, email__iexact=email).first()
    if existing:
        customer_cache[cache_key] = existing
        return existing

    customer = Customer.objects.create(
        tenant=tenant,
        name=name or email,
        email=email,
        phone=phone,
        company_name=company_name,
    )
    customer_cache[cache_key] = customer
    return customer


def _import_customers(
    rows: list[dict[str, str]],
    tenant: Tenant,
    stats: ImportStats,
    customer_cache: dict[str, Customer],
) -> None:
    """Step A: Import customers from WooCommerce user export CSV."""
    for i, row in enumerate(rows, start=2):  # row 1 = header
        email = row.get("billing_email", "").strip()
        roles = row.get("roles", "").strip().lower()

        if not email:
            stats.warnings.append(f"Customers CSV row {i}: no billing_email, skipped")
            stats.customers_skipped += 1
            continue

        if "administrator" in roles:
            stats.customers_skipped += 1
            continue

        first_name = row.get("billing_first_name", "").strip()
        last_name = row.get("billing_last_name", "").strip()
        name = _build_customer_name(first_name, last_name)
        phone = row.get("billing_phone", "").strip()
        company_name = row.get("billing_company", "").strip()

        cache_key = email.lower()
        if cache_key in customer_cache:
            stats.warnings.append(f"Customers CSV row {i}: duplicate email {email}, skipped")
            stats.customers_skipped += 1
            continue

        customer = _get_or_create_customer(
            tenant=tenant,
            email=email,
            name=name,
            phone=phone,
            company_name=company_name,
            customer_cache=customer_cache,
        )
        if customer is None:
            stats.customers_skipped += 1
            continue

        stats.customers_created += 1

        if "b2b" in roles:
            stats.warnings.append(
                f"Customers CSV row {i}: customer {email} has B2B role (not auto-converted)"
            )

        # Create billing address if address fields are present
        addr_1 = row.get("billing_address_1", "").strip()
        if addr_1:
            Address.objects.get_or_create(
                customer=customer,
                kind=Address.KIND_BILLING,
                defaults={
                    "company": company_name,
                    "first_name": first_name,
                    "last_name": last_name,
                    "email": email,
                    "phone": phone,
                    "address_1": addr_1,
                    "address_2": row.get("billing_address_2", "").strip(),
                    "postcode": row.get("billing_postcode", "").strip(),
                    "city": row.get("billing_city", "").strip(),
                    "country": row.get("billing_country", "").strip(),
                },
            )


def _import_guest_customers(
    order_rows: list[dict[str, str]],
    tenant: Tenant,
    stats: ImportStats,
    customer_cache: dict[str, Customer],
) -> None:
    """Step B: Create customers from order billing data for guests not in customer export."""
    for row in order_rows:
        if row.get("status", "").strip() != "completed":
            continue

        email = row.get("billing_email", "").strip()
        if not email or email.lower() in customer_cache:
            continue

        first_name = row.get("billing_first_name", "").strip()
        last_name = row.get("billing_last_name", "").strip()
        name = _build_customer_name(first_name, last_name)
        phone = row.get("billing_phone", "").strip()
        company_name = row.get("billing_company", "").strip()

        customer = _get_or_create_customer(
            tenant=tenant,
            email=email,
            name=name,
            phone=phone,
            company_name=company_name,
            customer_cache=customer_cache,
        )
        if customer:
            stats.guest_customers_created += 1


def _collect_products_from_orders(
    order_rows: list[dict[str, str]],
) -> dict[str, dict[str, str]]:
    """Collect unique products from all order line items.

    Returns dict keyed by woo product_id (or name as fallback) ->
    {"name": ..., "sku": ..., "product_id": ...}.
    """
    products: dict[str, dict[str, str]] = {}
    for row in order_rows:
        if row.get("status", "").strip() != "completed":
            continue
        for col_idx in range(1, MAX_LINE_ITEMS + 1):
            raw = row.get(f"line_item_{col_idx}", "").strip()
            if not raw:
                break
            parsed = _parse_line_item(raw)
            product_key = parsed.get("product_id") or parsed.get("name", "")
            if product_key and product_key not in products:
                products[product_key] = {
                    "name": parsed.get("name", f"Product {product_key}"),
                    "sku": parsed.get("sku", ""),
                    "product_id": parsed.get("product_id", ""),
                }
    return products


def _import_products(
    order_rows: list[dict[str, str]],
    tenant: Tenant,
    stats: ImportStats,
) -> dict[str, Product]:
    """Step C: Resolve platform Product records for imported line items.

    Matching order (prefer hergebruik boven duplicaat aanmaken):
    1. Actief Product met zelfde SKU (alleen als woo_sku aanwezig)
    2. Actief Product met zelfde naam (exacte match)
    3. Archived Product met zelfde SKU (eerder geïmporteerd)
    4. Archived Product met zelfde naam
    5. Nieuw archived Product aanmaken

    Returns mapping of woo product_id -> platform Product.
    """
    product_map: dict[str, Product] = {}
    unique_products = _collect_products_from_orders(order_rows)

    for product_key, info in unique_products.items():
        woo_sku = info["sku"]
        woo_name = info["name"]

        existing: Product | None = None

        # 1. Actief op SKU
        if woo_sku:
            existing = Product.objects.filter(tenant=tenant, is_archived=False, sku=woo_sku).first()

        # 2. Actief op naam
        if existing is None:
            existing = Product.objects.filter(
                tenant=tenant, is_archived=False, name=woo_name
            ).first()

        # 3. Archived op SKU (eerder geïmporteerd)
        if existing is None and woo_sku:
            existing = Product.objects.filter(tenant=tenant, is_archived=True, sku=woo_sku).first()

        # 4. Archived op naam
        if existing is None:
            existing = Product.objects.filter(
                tenant=tenant, is_archived=True, name=woo_name
            ).first()

        if existing is not None:
            product_map[product_key] = existing
            stats.products_skipped += 1
            continue

        # 5. Nieuw archived Product
        product = Product.objects.create(
            tenant=tenant,
            name=woo_name,
            sku=woo_sku,
            is_active=False,
            is_archived=True,
        )
        product_map[product_key] = product
        stats.products_created += 1

    return product_map


def _import_orders(
    order_rows: list[dict[str, str]],
    tenant: Tenant,
    stats: ImportStats,
    customer_cache: dict[str, Customer],
    product_map: dict[str, Product],
) -> None:
    """Step D+E: Import orders and their line items."""
    for i, row in enumerate(order_rows, start=2):
        if row.get("status", "").strip() != "completed":
            continue

        order_id = row.get("order_id", "").strip()
        if not order_id:
            stats.warnings.append(f"Orders CSV row {i}: no order_id, skipped")
            stats.orders_skipped += 1
            continue

        import_ref = f"woo:{order_id}"

        # Idempotency: skip if already imported
        if Order.objects.filter(tenant=tenant, import_reference=import_ref).exists():
            stats.orders_skipped += 1
            continue

        # Find customer by email
        email = row.get("billing_email", "").strip()
        if not email:
            stats.warnings.append(f"Orders CSV row {i}: no billing_email, skipped")
            stats.orders_skipped += 1
            continue

        customer = customer_cache.get(email.lower())
        if not customer:
            stats.errors.append(f"Orders CSV row {i}: customer {email} not found in cache, skipped")
            stats.orders_skipped += 1
            continue

        # Parse order date
        order_date_str = row.get("order_date", "").strip()
        order_date = parse_datetime(order_date_str) if order_date_str else None
        if not order_date:
            order_date = timezone.now()
            stats.warnings.append(
                f"Orders CSV row {i}: could not parse order_date '{order_date_str}', using now()"
            )

        # Make order_date timezone-aware if naive
        if timezone.is_naive(order_date):
            order_date = timezone.make_aware(order_date)

        order_total = _parse_decimal(row.get("order_total", ""))
        tax_total = _parse_decimal(row.get("tax_total", ""))
        order_number = row.get("order_number", order_id).strip()
        notes = row.get("customer_note", "").strip()
        payment_method = _map_payment_method(row.get("payment_method", ""))

        # Dummy timestamp to prevent cron jobs from ever emailing imported orders
        sentinel_dt = order_date

        order = Order.objects.create(
            tenant=tenant,
            customer=customer,
            order_number=f"WOO-{order_number}",
            import_reference=import_ref,
            status="completed",
            is_seen=True,
            fulfilment_type="pickup",
            pickup_date=None,
            order_date=order_date,
            total=order_total,
            total_tax=tax_total,
            notes=notes,
            payment_method=payment_method,
            # Email idempotency sentinels — prevents all cron-triggered emails
            confirmation_email_sent_at=sentinel_dt,
            bakery_notification_sent_at=sentinel_dt,
            review_request_sent_at=sentinel_dt,
            checkout_reminder_sent_at=sentinel_dt,
            payment_reminder_sent_at=sentinel_dt,
            baking_reminder_sent_at=sentinel_dt,
            # Denormalized billing fields
            billing_company=row.get("billing_company", "").strip(),
            billing_name=_build_customer_name(
                row.get("billing_first_name", "").strip(),
                row.get("billing_last_name", "").strip(),
            ),
            billing_email=email,
            billing_phone=row.get("billing_phone", "").strip(),
            billing_address_1=row.get("billing_address_1", "").strip(),
            billing_address_2=row.get("billing_address_2", "").strip(),
            billing_postcode=row.get("billing_postcode", "").strip(),
            billing_city=row.get("billing_city", "").strip(),
            billing_country=row.get("billing_country", "").strip(),
            # Denormalized shipping fields
            shipping_company=row.get("shipping_company", "").strip(),
            shipping_name=_build_customer_name(
                row.get("shipping_first_name", "").strip(),
                row.get("shipping_last_name", "").strip(),
            ),
            shipping_address_1=row.get("shipping_address_1", "").strip(),
            shipping_address_2=row.get("shipping_address_2", "").strip(),
            shipping_postcode=row.get("shipping_postcode", "").strip(),
            shipping_city=row.get("shipping_city", "").strip(),
            shipping_country=row.get("shipping_country", "").strip(),
        )

        stats.orders_created += 1

        # Step E: Create order lines
        _import_order_lines(row, order, product_map, stats, i)


def _import_order_lines(
    row: dict[str, str],
    order: Order,
    product_map: dict[str, Product],
    stats: ImportStats,
    csv_row_num: int,
) -> None:
    """Parse line_item_N columns and create OrderLine records."""
    for col_idx in range(1, MAX_LINE_ITEMS + 1):
        raw = row.get(f"line_item_{col_idx}", "").strip()
        if not raw:
            break

        parsed = _parse_line_item(raw)
        product_key = parsed.get("product_id") or parsed.get("name", "")
        product = product_map.get(product_key)

        if not product:
            stats.warnings.append(
                f"Orders CSV row {csv_row_num}, line_item_{col_idx}: "
                f"product '{product_key}' not in product map, skipped"
            )
            continue

        try:
            quantity = int(parsed.get("quantity", "1"))
        except ValueError:
            quantity = 1

        total = _parse_decimal(parsed.get("total", "0"))
        tax = _parse_decimal(parsed.get("tax", "0"))

        # Calculate unit price and tax rate
        unit_price = (total / quantity).quantize(Decimal("0.01")) if quantity > 0 else total
        # tax_rate moet een decimaal zijn (0.0900 voor 9%), NIET een percentage.
        # Prefer product.vat_category.rate als authoritative snapshot zodat we
        # consistent blijven met eigen orders; fallback naar afgeleid ratio
        # (zonder * 100) als het product nog geen VAT-categorie heeft.
        if product.vat_category is not None:
            tax_rate = product.vat_category.rate
        elif total > 0:
            tax_rate = (tax / total).quantize(Decimal("0.0001"))
        else:
            tax_rate = Decimal("0.0000")

        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=quantity,
            unit_price=unit_price,
            total_price=total,
            total_tax=tax,
            tax_rate=tax_rate,
        )
        stats.lines_created += 1


class Command(BaseCommand):
    help = "Import WooCommerce klant- en orderdata vanuit CSV-exports"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--tenant",
            type=str,
            required=True,
            help="Tenant slug (bijv. 'mijn-bakkerij')",
        )
        parser.add_argument(
            "--customers",
            type=str,
            required=True,
            help="Pad naar WooCommerce customer export CSV",
        )
        parser.add_argument(
            "--orders",
            type=str,
            required=True,
            help="Pad naar WooCommerce order export CSV",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Doorloop alle logica maar schrijf niets naar de database",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        tenant_slug: str = options["tenant"]
        customers_csv: str = options["customers"]
        orders_csv: str = options["orders"]
        dry_run: bool = options["dry_run"]
        self._verbosity: int = options["verbosity"]

        # Resolve tenant
        try:
            tenant = Tenant.objects.get(slug=tenant_slug)
        except Tenant.DoesNotExist:
            raise CommandError(f"Tenant '{tenant_slug}' not found") from None

        if self._verbosity >= 1:
            self.stdout.write(
                f"Importing WooCommerce data for tenant '{tenant.name}' ({tenant.slug})"
            )
            if dry_run:
                self.stdout.write(self.style.WARNING("DRY RUN — no database changes"))

        # Read CSVs
        try:
            customer_rows = _read_csv(customers_csv)
        except FileNotFoundError:
            raise CommandError(f"Customers CSV not found: {customers_csv}") from None

        try:
            order_rows = _read_csv(orders_csv)
        except FileNotFoundError:
            raise CommandError(f"Orders CSV not found: {orders_csv}") from None

        stats = ImportStats()
        customer_cache: dict[str, Customer] = {}

        if dry_run:
            self._dry_run(customer_rows, order_rows, stats)
        else:
            with transaction.atomic():
                # Step A: Import customers from customer export
                _import_customers(customer_rows, tenant, stats, customer_cache)

                # Step B: Create guest customers from orders
                _import_guest_customers(order_rows, tenant, stats, customer_cache)

                # Step C: Create inactive products
                product_map = _import_products(order_rows, tenant, stats)

                # Step D+E: Import orders and order lines
                _import_orders(order_rows, tenant, stats, customer_cache, product_map)

        self._print_summary(stats, dry_run)

    def _dry_run(
        self,
        customer_rows: list[dict[str, str]],
        order_rows: list[dict[str, str]],
        stats: ImportStats,
    ) -> None:
        """Simulate import and report what would happen."""
        # Count customers that would be created
        seen_emails: set[str] = set()
        for row in customer_rows:
            email = row.get("billing_email", "").strip().lower()
            roles = row.get("roles", "").strip().lower()
            if not email or "administrator" in roles:
                stats.customers_skipped += 1
                continue
            if email in seen_emails:
                stats.customers_skipped += 1
                continue
            seen_emails.add(email)
            stats.customers_created += 1

        # Count guest customers from orders
        for row in order_rows:
            if row.get("status", "").strip() != "completed":
                continue
            email = row.get("billing_email", "").strip().lower()
            if email and email not in seen_emails:
                seen_emails.add(email)
                stats.guest_customers_created += 1

        # Count unique products
        unique_products = _collect_products_from_orders(order_rows)
        stats.products_created = len(unique_products)

        # Count orders and lines
        for row in order_rows:
            if row.get("status", "").strip() != "completed":
                continue
            order_id = row.get("order_id", "").strip()
            email = row.get("billing_email", "").strip().lower()
            if not order_id or not email or email not in seen_emails:
                stats.orders_skipped += 1
                continue
            stats.orders_created += 1
            for col_idx in range(1, MAX_LINE_ITEMS + 1):
                raw = row.get(f"line_item_{col_idx}", "").strip()
                if not raw:
                    break
                stats.lines_created += 1

    def _print_summary(self, stats: ImportStats, dry_run: bool) -> None:
        """Print import summary to stdout (respects verbosity)."""
        if self._verbosity < 1:
            return
        prefix = "[DRY RUN] " if dry_run else ""
        self.stdout.write("")
        self.stdout.write(f"{prefix}=== Import Summary ===")
        self.stdout.write(f"  Customers created:       {stats.customers_created}")
        self.stdout.write(f"  Guest customers created: {stats.guest_customers_created}")
        self.stdout.write(f"  Customers skipped:       {stats.customers_skipped}")
        self.stdout.write(f"  Products created:        {stats.products_created}")
        self.stdout.write(f"  Products skipped:        {stats.products_skipped}")
        self.stdout.write(f"  Orders created:          {stats.orders_created}")
        self.stdout.write(f"  Orders skipped:          {stats.orders_skipped}")
        self.stdout.write(f"  Order lines created:     {stats.lines_created}")

        if stats.warnings:
            self.stdout.write("")
            self.stdout.write(self.style.WARNING(f"{prefix}Warnings ({len(stats.warnings)}):"))
            for w in stats.warnings:
                self.stdout.write(f"  - {w}")

        if stats.errors:
            self.stdout.write("")
            self.stdout.write(self.style.ERROR(f"{prefix}Errors ({len(stats.errors)}):"))
            for e in stats.errors:
                self.stdout.write(f"  - {e}")

        if not stats.errors:
            self.stdout.write("")
            self.stdout.write(self.style.SUCCESS(f"{prefix}Import completed successfully"))
