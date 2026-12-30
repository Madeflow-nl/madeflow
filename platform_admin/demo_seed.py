"""Demo seed data for onboarded tenants.

Creates realistic demo customers, orders, invoices, daily revenue,
recipes, and production batches using the tenant's own (scraped) products.
All demo data is tagged for easy cleanup (DEMO- prefix, @example.com emails).
"""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.core.management import call_command
from django.db import transaction
from django.utils import timezone

from core.models import Tenant
from customers.models import Address, Customer
from orders.models import (
    DailyRevenue,
    Invoice,
    Order,
    OrderLine,
    OrderStatusLog,
    PickupLocation,
)
from production.models import ProductionBatch
from products.models import PriceCategory, ProductPrice

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Demo customer definitions
# ---------------------------------------------------------------------------

_RETAIL_CUSTOMERS: list[dict[str, str]] = [
    {
        "name": "Jan de Vries",
        "phone": "06-12345678",
        "city": "Utrecht",
        "address": "Bakkerstraat 12",
        "postcode": "3511 AB",
    },
    {
        "name": "Sophie Bakker",
        "phone": "06-23456789",
        "city": "Amsterdam",
        "address": "Prinsengracht 88",
        "postcode": "1015 DG",
    },
    {
        "name": "Pieter Jansen",
        "phone": "06-34567890",
        "city": "Rotterdam",
        "address": "Lijnbaan 45",
        "postcode": "3012 EH",
    },
    {
        "name": "Maria van den Berg",
        "phone": "06-45678901",
        "city": "Den Haag",
        "address": "Noordeinde 23",
        "postcode": "2514 GB",
    },
    {
        "name": "Thomas Visser",
        "phone": "06-56789012",
        "city": "Leiden",
        "address": "Breestraat 7",
        "postcode": "2311 CH",
    },
    {
        "name": "Anna Smit",
        "phone": "06-67890123",
        "city": "Haarlem",
        "address": "Grote Markt 5",
        "postcode": "2011 RC",
    },
    {
        "name": "Willem de Boer",
        "phone": "06-78901234",
        "city": "Delft",
        "address": "Markt 31",
        "postcode": "2611 GP",
    },
    {
        "name": "Lisa Mulder",
        "phone": "06-89012345",
        "city": "Amersfoort",
        "address": "Langestraat 19",
        "postcode": "3811 NB",
    },
    {
        "name": "Kees van Dijk",
        "phone": "06-90123456",
        "city": "Gouda",
        "address": "Kleiweg 14",
        "postcode": "2801 BC",
    },
    {
        "name": "Emma Bos",
        "phone": "06-11234567",
        "city": "Arnhem",
        "address": "Korenmarkt 8",
        "postcode": "6811 GW",
    },
]

_HORECA_CUSTOMERS: list[dict[str, str]] = [
    {
        "name": "Fatima El Amrani",
        "company_name": "Hotel De Gouden Leeuw",
        "phone": "030-2345678",
        "city": "Utrecht",
        "address": "Stationsplein 4",
        "postcode": "3511 ED",
    },
    {
        "name": "Gerard van Houten",
        "company_name": "Restaurant Het Ambacht",
        "phone": "020-3456789",
        "city": "Amsterdam",
        "address": "Herengracht 120",
        "postcode": "1015 BT",
    },
]

_GROOTHANDEL_CUSTOMERS: list[dict[str, str]] = [
    {
        "name": "Noor Vermeer",
        "company_name": "Cafe De Drie Graefjes",
        "phone": "010-4567890",
        "city": "Rotterdam",
        "address": "Witte de Withstraat 55",
        "postcode": "3012 BM",
    },
    {
        "name": "Bas Groen",
        "company_name": "Cateringbedrijf Smullers",
        "phone": "070-5678901",
        "city": "Den Haag",
        "address": "Laan van Meerdervoort 90",
        "postcode": "2517 AR",
    },
]


# ---------------------------------------------------------------------------
# Result dataclass
# ---------------------------------------------------------------------------


@dataclass
class DemoSeedResult:
    customers_created: int = 0
    orders_created: int = 0
    invoices_created: int = 0
    daily_revenues_created: int = 0
    production_batches_created: int = 0
    recipes_seeded: bool = False
    messages: list[str] = field(default_factory=list)


@dataclass
class DemoRemoveResult:
    orders_removed: int = 0
    customers_removed: int = 0
    invoices_removed: int = 0
    daily_revenues_removed: int = 0
    production_batches_removed: int = 0
    recipes_cleared: bool = False
    messages: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def seed_demo_data(
    tenant: Tenant,
    orders_per_day: int | None = None,
    future_days: int = 0,
    recepten: bool | None = None,
) -> DemoSeedResult:
    """Seed demo data for an onboarded tenant using its own products.

    ``orders_per_day`` vult elke dag met (minimaal) dat aantal orders i.p.v.
    de standaard 1-3; ``future_days`` voegt komende dagen toe. ``recepten``: de
    voorbeeldrecepten erbij; standaard (None) alleen als de bakkerij nog geen eigen
    recepten heeft, zodat haar eigen recepturen nooit tussen voorbeelden komen te staan.
    """
    random.seed(42)
    result = DemoSeedResult()

    # Need products to generate orders
    from products.models import Product

    products = list(Product.objects.filter(tenant=tenant, is_active=True, parent__isnull=True))
    if not products:
        result.messages.append("Geen actieve producten gevonden - orders overgeslagen")

    with transaction.atomic():
        _seed_customers(tenant, result)
        if products:
            _seed_orders(tenant, result, orders_per_day=orders_per_day, future_days=future_days)
        _seed_production_batches(tenant, result)

    # Invoices use InvoiceCounter with its own atomic block
    if products and result.orders_created > 0:
        _seed_invoices(tenant, result)

    # Daily revenue after invoices (so invoice-linked orders are excluded)
    if products and result.orders_created > 0:
        _seed_daily_revenue(tenant, result)

    # Voorbeeldrecepten via het management command, niet over eigen recepten heen.
    if recepten is None:
        from recipes.models import Recipe

        recepten = not Recipe.objects.filter(tenant=tenant).exists()
    if recepten:
        _seed_recipes(tenant, result)
    else:
        result.messages.append("Voorbeeldrecepten overgeslagen: de bakkerij heeft eigen recepten")

    # Geleide demo-rondleiding: top-3 producten + één gesloten dag klaarzetten
    # (fail-closed op niet-demo). Zo klopt het tour-verhaal bij elke scraper-demo.
    from demo_tour.services import prepare_demo_tour_showcase

    prepare_demo_tour_showcase(tenant)

    return result


def remove_demo_data(tenant: Tenant) -> DemoRemoveResult:
    """Remove demo data without touching real tenant data."""
    result = DemoRemoveResult()

    with transaction.atomic():
        demo_orders = Order.objects.filter(tenant=tenant, order_number__startswith="DEMO-")

        # 1. Collect linked invoice and daily_revenue PKs before deleting orders
        invoice_ids = set(
            demo_orders.exclude(invoice__isnull=True).values_list("invoice_id", flat=True)
        )
        dr_ids = set(
            demo_orders.exclude(daily_revenue__isnull=True).values_list(
                "daily_revenue_id", flat=True
            )
        )

        # 2. Unlink orders from invoices/daily_revenue so PROTECT doesn't block
        demo_orders.update(invoice=None, daily_revenue=None)

        # 3. Delete demo orders (cascades to OrderLine, OrderStatusLog)
        order_count, _ = demo_orders.delete()
        result.orders_removed = order_count

        # 4. Now safe to delete orphaned invoices and daily revenues
        if invoice_ids:
            result.invoices_removed = Invoice.objects.filter(pk__in=invoice_ids).delete()[0]
        if dr_ids:
            result.daily_revenues_removed = DailyRevenue.objects.filter(pk__in=dr_ids).delete()[0]
            # De regels van die dagomzetten gaan mee; anders blijven ze als wees achter.
            from orders.services.accounting_entry_purge import purge_accounting_list

            purge_accounting_list(tenant, dr_ids)

        # 3. Delete demo customers (@example.com) that have no remaining orders
        demo_customers = Customer.objects.filter(
            tenant=tenant, email__endswith="@example.com"
        ).exclude(is_system=True)

        # Only delete customers without real orders
        safe_to_delete = demo_customers.exclude(
            pk__in=Order.objects.filter(tenant=tenant).values_list("customer_id", flat=True)
        )
        # Delete addresses first
        Address.objects.filter(customer__in=safe_to_delete).delete()
        cust_count, _ = safe_to_delete.delete()
        result.customers_removed = cust_count

        # 4. Delete production batches without orders
        batch_count, _ = (
            ProductionBatch.objects.filter(tenant=tenant, is_locked=False)
            .exclude(
                pickup_date__in=Order.objects.filter(tenant=tenant).values_list(
                    "pickup_date", flat=True
                )
            )
            .delete()
        )
        result.production_batches_removed = batch_count

    # 5. Alleen de voorbeeldrecepten opruimen; eigen recepten en ingrediënten blijven staan.
    # (Vroeger: seed_recipes --clear, en dat wiste álle recepten van de bakkerij.)
    try:
        from platform_admin.demo_recepten import ruim_voorbeeldrecepten_op

        result.recipes_cleared = ruim_voorbeeldrecepten_op(tenant) > 0
    except Exception as exc:
        result.messages.append(f"Recepten opruimen mislukt: {exc}")

    result.messages.append(
        f"Demo data verwijderd: {result.orders_removed} orders, "
        f"{result.customers_removed} klanten, {result.invoices_removed} facturen"
    )
    return result


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _seed_customers(tenant: Tenant, result: DemoSeedResult) -> None:
    """Create demo customers with addresses."""
    retail_cat = PriceCategory.objects.filter(tenant=tenant, slug="retail").first()
    horeca_cat = PriceCategory.objects.filter(tenant=tenant, slug="horeca").first()
    groothandel_cat = PriceCategory.objects.filter(tenant=tenant, slug="groothandel").first()

    created = 0
    for cust_def in _RETAIL_CUSTOMERS:
        created += _create_customer(tenant, cust_def, retail_cat)

    for cust_def in _HORECA_CUSTOMERS:
        created += _create_customer(tenant, cust_def, horeca_cat or retail_cat)

    for cust_def in _GROOTHANDEL_CUSTOMERS:
        created += _create_customer(tenant, cust_def, groothandel_cat or retail_cat)

    result.customers_created = created
    result.messages.append(f"{created} demo klanten aangemaakt")


def _create_customer(
    tenant: Tenant,
    cust_def: dict[str, str],
    price_category: PriceCategory | None,
) -> int:
    """Create a single demo customer with billing address. Returns 1 if created, 0 if exists."""
    first, last = cust_def["name"].split(" ", 1)
    email = f"{first.lower()}.{last.lower().replace(' ', '')}@example.com"

    defaults: dict[str, object] = {
        "name": cust_def["name"],
        "phone": cust_def["phone"],
    }
    if price_category:
        defaults["price_category"] = price_category
    if "company_name" in cust_def:
        defaults["company_name"] = cust_def["company_name"]

    customer, created = Customer.objects.get_or_create(
        tenant=tenant,
        email=email,
        defaults=defaults,
    )
    if created:
        Address.objects.get_or_create(
            customer=customer,
            kind=Address.KIND_BILLING,
            defaults={
                "first_name": first,
                "last_name": last,
                "company": cust_def.get("company_name", ""),
                "address_1": cust_def["address"],
                "postcode": cust_def["postcode"],
                "city": cust_def["city"],
                "country": "NL",
            },
        )
    return 1 if created else 0


def _num_orders_for_day(day_offset: int, orders_per_day: int | None) -> int:
    """Aantal demo-orders voor een dag. ``orders_per_day`` forceert een vol gevulde dag."""
    if orders_per_day is not None:
        # Elke dag minimaal het gevraagde aantal, met wat natuurlijke variatie.
        return random.randint(orders_per_day, orders_per_day + 3)
    if day_offset <= 3:
        return random.randint(1, 3)
    if day_offset <= 7:
        return random.randint(1, 2)
    return 1


def _status_for_day(day_offset: int) -> str:
    """Order-status op basis van leeftijd (toekomst/vandaag = open, ouder = afgerond)."""
    if day_offset > 7:
        return "completed"
    if day_offset > 3:
        return random.choice(["completed", "completed", "processing"])
    if day_offset > 1:
        return random.choice(["processing", "ready_pickup", "completed"])
    if day_offset == 1:
        return random.choice(["processing", "ready_pickup", "pending"])
    return random.choice(["pending", "pending", "processing"])


def _seed_orders(
    tenant: Tenant,
    result: DemoSeedResult,
    orders_per_day: int | None = None,
    future_days: int = 0,
) -> None:
    """Generate demo orders.

    Standaard: 1-3 per dag over de afgelopen 14 dagen. Met ``orders_per_day``
    krijgt elke dag minimaal dat aantal (plus wat variatie), en ``future_days``
    voegt komende dagen toe zodat de Morgen-tab en de rondleiding gevuld zijn.
    Circa 35% van de orders krijgt een realistische opmerking (``notes``), zodat
    de rondleidingstap "Opmerkingen checken" een echte opmerking laat zien.
    """
    # Idempotency
    if Order.objects.filter(tenant=tenant, order_number__startswith="DEMO-").exists():
        existing = Order.objects.filter(tenant=tenant, order_number__startswith="DEMO-").count()
        result.messages.append(f"Orders: {existing} bestaan al, overgeslagen")
        result.orders_created = existing
        return

    from products.models import Product

    products = list(
        Product.objects.filter(tenant=tenant, is_active=True, parent__isnull=True).select_related(
            "vat_category"
        )
    )
    if not products:
        return

    # Load retail prices
    retail_prices: dict[int, Decimal] = {}
    for pp in ProductPrice.objects.filter(product__tenant=tenant, category__slug="retail"):
        retail_prices[pp.product_id] = pp.price

    # Also include child product prices
    children = list(
        Product.objects.filter(tenant=tenant, parent__isnull=False).select_related("vat_category")
    )
    children_by_parent: dict[int, list[Product]] = {}
    for child in children:
        assert child.parent_id is not None
        children_by_parent.setdefault(child.parent_id, []).append(child)

    customers = list(
        Customer.objects.filter(tenant=tenant)
        .exclude(is_system=True)
        .select_related("price_category")
    )
    if not customers:
        return

    locations = list(PickupLocation.objects.filter(tenant=tenant, is_active=True))
    if not locations:
        return

    from core.demo_utils import _ORDER_REMARKS, demo_line_totals
    from pricing.utils import price_excl_to_incl
    from pricing.vat import compute_totals

    today = date.today()
    tax_rate = Decimal("0.0900")

    all_orders: list[Order] = []
    all_lines_data: list[list[OrderLine]] = []
    seq = 0

    for day_offset in range(14, -future_days - 1, -1):
        current_date = today - timedelta(days=day_offset)

        num_orders = _num_orders_for_day(day_offset, orders_per_day)

        for _ in range(num_orders):
            seq += 1
            customer = random.choice(customers)
            location = random.choice(locations)
            # B2C (retail) = incl-prijzen, B2B (wholesale) = excl-prijzen.
            incl_mode = bool(customer.price_category and customer.price_category.display_incl_vat)

            status = _status_for_day(day_offset)

            # Fulfilment
            fulfilment = random.choices(
                ["pickup", "delivery", "counter"],
                weights=[70, 20, 10],
                k=1,
            )[0]

            # Payment method
            if customer.company_name and random.random() < 0.5:
                payment = "on_account"
            else:
                payment = random.choices(
                    ["cod", "mollie"],
                    weights=[70, 30],
                    k=1,
                )[0]

            # Build order lines (2-5 products per order)
            num_lines = random.randint(2, 5)
            chosen_products = random.sample(products, min(num_lines, len(products)))

            lines: list[OrderLine] = []

            for product in chosen_products:
                # Use child if available, else parent
                orderable = children_by_parent.get(product.pk)
                if orderable:
                    prod = random.choice(orderable)
                else:
                    prod = product

                price = retail_prices.get(prod.pk) or retail_prices.get(product.pk)
                if not price:
                    continue

                qty = random.randint(1, 4)
                vat_rate = prod.vat_category.rate if prod.vat_category else tax_rate
                total_price, line_tax = demo_line_totals(
                    price, qty, vat_rate, prices_include_vat=incl_mode
                )

                lines.append(
                    OrderLine(
                        product=prod,
                        quantity=qty,
                        unit_price=price,
                        unit_price_incl=(
                            price_excl_to_incl(price, vat_rate) if incl_mode else None
                        ),
                        total_price=total_price,
                        total_tax=line_tax,
                        tax_rate=vat_rate,
                    )
                )

            if not lines:
                continue

            # Order-totalen per tarief via de centrale module, in de stand van de klant.
            vat_lines = [
                (
                    (
                        (ol.total_price + (ol.total_tax or Decimal("0.00")))
                        if incl_mode
                        else ol.total_price
                    ),
                    ol.tax_rate or tax_rate,
                )
                for ol in lines
            ]
            _, order_tax, order_total = compute_totals(vat_lines, prices_include_vat=incl_mode)

            addr = Address.objects.filter(customer=customer, kind=Address.KIND_BILLING).first()

            order_dt = timezone.make_aware(
                datetime(
                    current_date.year,
                    current_date.month,
                    current_date.day,
                    random.randint(7, 18),
                    random.randint(0, 59),
                )
            )

            notes = random.choice(_ORDER_REMARKS) if random.random() < 0.35 else ""

            order = Order(
                tenant=tenant,
                order_number=f"DEMO-{current_date.year}-{seq:04d}",
                customer=customer,
                pickup_date=current_date,
                notes=notes,
                pickup_location=location if fulfilment == "pickup" else None,
                status=status,
                # bulk_create slaat de transitie-service over; zet completed_at hier
                # (order_date als proxy) zodat de demo-dagomzet niet leegloopt na COMMIT_4.
                completed_at=order_dt if status == "completed" else None,
                payment_method=payment,
                order_date=order_dt,
                total=order_total,
                total_tax=order_tax,
                fulfilment_type=fulfilment,
                production_date=current_date - timedelta(days=tenant.production_lead_days),
                is_seen=day_offset > 0,
                billing_company=customer.company_name,
                billing_name=customer.name,
                billing_email=customer.email,
                billing_phone=customer.phone,
                billing_address_1=addr.address_1 if addr else "",
                billing_postcode=addr.postcode if addr else "",
                billing_city=addr.city if addr else "",
                billing_country=addr.country if addr else "NL",
            )
            all_orders.append(order)
            all_lines_data.append(lines)

    # Bulk create orders
    Order.objects.bulk_create(all_orders, batch_size=500)

    # Set FK on lines, then bulk create
    all_lines: list[OrderLine] = []
    for order, lines in zip(all_orders, all_lines_data, strict=False):
        for line in lines:
            line.order = order
            all_lines.append(line)
    OrderLine.objects.bulk_create(all_lines, batch_size=500)

    # Status logs
    all_logs: list[OrderStatusLog] = []
    for order in all_orders:
        all_logs.append(
            OrderStatusLog(
                order=order,
                old_status="",
                new_status="pending",
                via="webshop",
            )
        )
        if order.status in ("completed", "processing", "ready_pickup"):
            all_logs.append(
                OrderStatusLog(
                    order=order,
                    old_status="pending",
                    new_status=order.status,
                    via="backoffice",
                )
            )
    OrderStatusLog.objects.bulk_create(all_logs, batch_size=500)

    result.orders_created = len(all_orders)
    result.messages.append(f"{len(all_orders)} demo orders aangemaakt met {len(all_lines)} regels")


def _seed_invoices(tenant: Tenant, result: DemoSeedResult) -> None:
    """Create invoices for ~5 completed demo orders."""
    # Skip if invoices already exist for demo orders
    if Invoice.objects.filter(tenant=tenant, orders__order_number__startswith="DEMO-").exists():
        result.messages.append("Facturen bestaan al, overgeslagen")
        return

    # Ensure tenant has required fields for invoice creation
    changed = False
    if not tenant.kvk_number:
        tenant.kvk_number = "12345678"
        changed = True
    if not tenant.btw_number:
        tenant.btw_number = "NL123456789B01"
        changed = True
    if not tenant.iban:
        tenant.iban = "NL91ABNA0417164300"
        changed = True
    if changed:
        tenant.save(update_fields=["kvk_number", "btw_number", "iban"])

    from orders.services.invoice_service import create_invoice_for_order

    completed = list(
        Order.objects.filter(
            tenant=tenant,
            order_number__startswith="DEMO-",
            status="completed",
            invoice__isnull=True,
        )
        .select_related("customer")
        .order_by("pickup_date")[:5]
    )

    created = 0
    for order in completed:
        try:
            invoice = create_invoice_for_order(order, tenant)
            # Don't trigger accounting sync for demo data
            invoice.accounting_sync_status = ""
            invoice.save(update_fields=["accounting_sync_status"])
            created += 1
        except Exception:  # noqa: S112
            continue

    result.invoices_created = created
    result.messages.append(f"{created} demo facturen aangemaakt")


def _seed_daily_revenue(tenant: Tenant, result: DemoSeedResult) -> None:
    """Generate daily revenue for demo orders."""
    from orders.services.daily_revenue import generate_daily_revenue_range

    today = date.today()
    start = today - timedelta(days=14)

    revenues = generate_daily_revenue_range(tenant, start, today)

    # Don't trigger accounting sync for demo data
    if revenues:
        DailyRevenue.objects.filter(pk__in=[r.pk for r in revenues]).update(
            accounting_sync_status=""
        )

    result.daily_revenues_created = len(revenues)
    result.messages.append(f"{len(revenues)} dagomzetten aangemaakt")


def _seed_production_batches(tenant: Tenant, result: DemoSeedResult) -> None:
    """Create production batches for the coming 3 days."""
    today = date.today()
    locations = list(PickupLocation.objects.filter(tenant=tenant, is_active=True))

    created = 0
    for day_offset in range(1, 4):
        pickup_date = today + timedelta(days=day_offset)
        for location in locations:
            _, was_created = ProductionBatch.objects.get_or_create(
                tenant=tenant,
                pickup_date=pickup_date,
                pickup_location=location,
                defaults={"is_locked": False},
            )
            if was_created:
                created += 1

    result.production_batches_created = created
    result.messages.append(f"{created} productiebatches aangemaakt")


def _seed_recipes(tenant: Tenant, result: DemoSeedResult) -> None:
    """Seed recipes via the management command."""
    try:
        call_command("seed_recipes", "--tenant", tenant.slug, verbosity=0)
        result.recipes_seeded = True
        result.messages.append("Recepten aangemaakt")
    except Exception as exc:
        result.messages.append(f"Recepten seeden mislukt: {exc}")
