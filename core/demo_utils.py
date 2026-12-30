"""Shared helpers for generating demo orders.

Used by both ``seed_demo_data`` (initial seed) and ``refresh_demo_orders``
(daily cron refresh).
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.utils import timezone

from core.demo_product_pool import build_product_pool
from core.models import Tenant
from customers.models import Address, Customer
from orders.models import Order, OrderLine, PickupLocation
from pricing.utils import CENTS, price_excl_to_incl
from pricing.vat import compute_totals
from products.models import Product, ProductPrice

# Vaste ordernummer van de nette demo-bevestiging (variant, tekst, optie, opmerking). De
# demo-mail kiest hem bij voorkeur; de private rondleiding zaait hem.
SHOWCASE_ORDER_NUMBER = "DEMO-BEVESTIGING"


def rondleidingsorder(tenant: Tenant, morgen: date) -> Order | None:
    """De demo-order die de rondleiding en de pakbon/factuur-voorbeelden tonen.

    Voorkeur: een order met opmerking die morgen opgehaald wordt (zichtbaar in de
    tab Morgen), dan een order met opmerking, dan elke demo-order.
    """
    demo = Order.objects.filter(tenant=tenant, order_number__startswith="DEMO-").select_related(
        "customer"
    )
    met_opmerking = demo.exclude(notes="").order_by("-created_at")
    return (
        met_opmerking.filter(pickup_date=morgen).first()
        or met_opmerking.first()
        or demo.order_by("-created_at").first()
    )


# Realistic Dutch order remarks (~35% of orders get one)
_ORDER_REMARKS: list[str] = [
    "Graag voor 10:00 bezorgen",
    "Extra verpakken voor cadeau",
    "Zonder noten i.v.m. allergie",
    "Factuur op naam van bedrijf graag",
    "Graag dun gesneden",
    "Bel even als het klaar staat",
    "Bezorgen bij de achterdeur",
    "Allergisch voor sesamzaad",
    "Mag ook een dag eerder",
    "Graag apart inpakken",
    "Voor verjaardag, kaarsjes erbij?",
    "Niet voor 9:00 bezorgen a.u.b.",
    "Bij voorkeur warm meegeven",
    "Graag zo vers mogelijk",
    "2x dezelfde verpakking graag",
]


def demo_line_totals(
    line_excl: Decimal, qty: int, rate: Decimal, *, prices_include_vat: bool
) -> tuple[Decimal, Decimal]:
    """Bereken ``(total_price_excl, total_tax)`` voor een demo-regel.

    Consistent met de productie-prijslogica (``order_create._calculate_line_prices``):
    B2C (incl) rondt de incl-stuksprijs eerst af, B2B (excl) rekent over de
    excl-regel. ``line_excl`` is de excl-stuksprijs (incl eventuele toeslag).
    """
    if prices_include_vat:
        total_incl = price_excl_to_incl(line_excl, rate) * qty
        total_tax = (total_incl * rate / (1 + rate)).quantize(CENTS, rounding=ROUND_HALF_UP)
        return total_incl - total_tax, total_tax
    total_price = (line_excl * qty).quantize(CENTS, rounding=ROUND_HALF_UP)
    return total_price, (total_price * rate).quantize(CENTS, rounding=ROUND_HALF_UP)


@dataclass
class DemoOrderContext:
    """Pre-loaded reference data needed to generate demo orders."""

    tenant: Tenant
    customers: list[Customer]
    customer_weights: list[int]
    locations: list[PickupLocation]
    location_weights: list[int]
    product_pool: list[tuple[list[Product], str, str]]  # (orderable, cat_slug, parent_slug)
    pool_weights: list[int]
    retail_prices: dict[int, Decimal]
    options_by_slug: dict[str, list[tuple[str, Decimal]]]
    tax_rate: Decimal
    lead_days: int
    seasonal_months: dict[str, set[int]]
    addresses_by_customer: dict[int, Address | None] = field(default_factory=dict)


def build_demo_order_context(
    tenant: Tenant,
    products_config: dict[str, list[dict[str, Any]]],
    options_config: list[dict[str, Any]],
    category_weights: dict[str, int],
    seasonal_months: dict[str, set[int]],
) -> DemoOrderContext:
    """Load all reference data needed for demo order generation."""
    customers = list(Customer.objects.filter(tenant=tenant).select_related("price_category"))
    locations = list(PickupLocation.objects.filter(tenant=tenant, is_active=True))

    # Productpool: actieve producten die gebakken worden (core/demo_product_pool.py)
    product_pool, pool_weights = build_product_pool(tenant, products_config, category_weights)
    if not customers or not locations:
        # Geen klant of afhaalpunt (een gekopieerde demo heeft ze soms niet): lege pool, dus
        # geen order. random.choices op een lege lijst zou de cron voor alle demo's breken.
        product_pool, pool_weights = [], []

    # Load retail prices: product_id → Decimal
    retail_prices: dict[int, Decimal] = {}
    for pp in ProductPrice.objects.filter(product__tenant=tenant, category__slug="retail"):
        retail_prices[pp.product_id] = pp.price

    # Load product options: parent_slug → [(option_name, price_adjustment)]
    options_by_slug: dict[str, list[tuple[str, Decimal]]] = {}
    for opt_def in options_config:
        for slug in opt_def["slugs"]:
            options_by_slug.setdefault(slug, []).append(
                (opt_def["name"], Decimal(opt_def["price_adjustment"]))
            )

    # Customer weights: first 5 get 3× weight (vaste klanten)
    customer_weights = [3 if i < 5 else 1 for i in range(len(customers))]

    # Location weights: shop=50, market=15 each, reseller=20
    location_weights: list[int] = []
    for loc in locations:
        if loc.type == "shop":
            location_weights.append(50)
        elif loc.type == "market":
            location_weights.append(15)
        else:
            location_weights.append(20)

    # Pre-load billing addresses
    addresses_by_customer: dict[int, Address | None] = {}
    for addr in Address.objects.filter(customer__tenant=tenant, kind=Address.KIND_BILLING):
        addresses_by_customer[addr.customer_id] = addr

    return DemoOrderContext(
        tenant=tenant,
        customers=customers,
        customer_weights=customer_weights,
        locations=locations,
        location_weights=location_weights,
        product_pool=product_pool,
        pool_weights=pool_weights,
        retail_prices=retail_prices,
        options_by_slug=options_by_slug,
        tax_rate=Decimal("0.0900"),
        lead_days=tenant.production_lead_days,
        seasonal_months=seasonal_months,
        addresses_by_customer=addresses_by_customer,
    )


def filter_seasonal_products(
    product_pool: list[tuple[list[Product], str, str]],
    pool_weights: list[int],
    month: int,
    seasonal_months: dict[str, set[int]],
) -> tuple[list[tuple[list[Product], str, str]], list[int]]:
    """Filter product pool based on seasonal availability."""
    filtered_pool: list[tuple[list[Product], str, str]] = []
    filtered_weights: list[int] = []
    for i, (orderable, cat_slug, parent_slug) in enumerate(product_pool):
        season = seasonal_months.get(parent_slug)
        if season and month not in season:
            continue
        filtered_pool.append((orderable, cat_slug, parent_slug))
        filtered_weights.append(pool_weights[i])
    return filtered_pool, filtered_weights


def generate_demo_order(
    ctx: DemoOrderContext,
    order_date: date,
    sequence_number: int,
    status: str,
    available_pool: list[tuple[list[Product], str, str]] | None = None,
    available_weights: list[int] | None = None,
) -> tuple[Order, list[OrderLine]] | None:
    """Generate a single demo order with lines.

    Returns unsaved Order and OrderLine objects (caller does bulk_create),
    or ``None`` if no valid lines could be built.

    The *status* may be the placeholder ``"ready"``; it is resolved to
    ``ready_pickup`` or ``ready_shipping`` based on the chosen fulfilment type.
    """
    if available_pool is None or available_weights is None:
        available_pool, available_weights = filter_seasonal_products(
            ctx.product_pool, ctx.pool_weights, order_date.month, ctx.seasonal_months
        )

    if not available_pool:
        return None

    # ── Pick customer, location, fulfilment ────────────────────────
    customer = random.choices(ctx.customers, weights=ctx.customer_weights, k=1)[0]
    location = random.choices(ctx.locations, weights=ctx.location_weights, k=1)[0]

    fulfilment_roll = random.random()
    if fulfilment_roll < 0.70:
        fulfilment = "pickup"
    elif fulfilment_roll < 0.90:
        fulfilment = "delivery"
    else:
        fulfilment = "counter"

    # Payment method
    if customer.company_name and random.random() < 0.5:
        payment = "on_account"
    else:
        pay_roll = random.random()
        if pay_roll < 0.80:
            payment = "cod"
        elif pay_roll < 0.95:
            payment = "not_paid"
        else:
            payment = "on_account" if customer.company_name else "cod"

    # Resolve "ready" placeholder to correct variant
    if status == "ready":
        if fulfilment == "delivery":
            status = "ready_shipping"
        else:
            status = "ready_pickup"

    # ── Billing from customer + address ────────────────────────────
    addr = ctx.addresses_by_customer.get(customer.pk)

    # ── Build order lines ──────────────────────────────────────────
    # B2C (retail) = incl-prijzen, B2B (wholesale) = excl-prijzen.
    incl_mode = bool(customer.price_category and customer.price_category.display_incl_vat)
    num_lines = random.randint(3, 6)
    lines: list[OrderLine] = []

    # Pick products (no duplicates per order)
    chosen = random.choices(
        available_pool, weights=available_weights, k=min(num_lines, len(available_pool))
    )
    seen_parents: set[str] = set()
    unique_chosen: list[tuple[list[Product], str, str]] = []
    for item in chosen:
        if item[2] not in seen_parents:
            seen_parents.add(item[2])
            unique_chosen.append(item)

    for orderable, cat_slug, parent_slug in unique_chosen:
        product = random.choice(orderable)
        price = ctx.retail_prices.get(product.pk, Decimal("0.00"))
        if price == Decimal("0.00"):
            continue

        # Quantity based on category
        if cat_slug == "brood":
            qty = random.randint(1, 3)
        elif cat_slug == "gebak-en-taart":
            qty = 1 if product.weight_grams and product.weight_grams > 500 else random.randint(1, 3)
        elif cat_slug == "broodjes-en-viennoiserie":
            qty = random.randint(1, 5)
        elif cat_slug == "seizoen-en-specials":
            qty = random.randint(1, 2)
        else:
            qty = random.randint(1, 4)

        # Options (~30% chance if product has options)
        selected_opts: list[dict[str, str]] = []
        option_surcharge = Decimal("0.00")
        parent_opts = ctx.options_by_slug.get(parent_slug, [])
        if parent_opts and random.random() < 0.30:
            opt_name, opt_price = random.choice(parent_opts)
            selected_opts.append({"name": opt_name, "price": str(opt_price)})
            option_surcharge = opt_price

        unit_price = price
        line_excl = unit_price + option_surcharge
        total_price, line_tax = demo_line_totals(
            line_excl, qty, ctx.tax_rate, prices_include_vat=incl_mode
        )

        lines.append(
            OrderLine(
                # order set after bulk_create
                product=product,
                quantity=qty,
                unit_price=unit_price,
                unit_price_incl=(
                    price_excl_to_incl(line_excl, ctx.tax_rate) if incl_mode else None
                ),
                total_price=total_price,
                total_tax=line_tax,
                tax_rate=ctx.tax_rate,
                selected_options=selected_opts,
            )
        )

    if not lines:
        return None

    # Order-totalen per tarief via de centrale module, in de stand van de klant
    # (zelfde methode als order.recalculate_totals / de factuur).
    vat_lines = [
        (
            (ol.total_price + (ol.total_tax or Decimal("0.00"))) if incl_mode else ol.total_price,
            ctx.tax_rate,
        )
        for ol in lines
    ]
    _, order_tax, order_total = compute_totals(vat_lines, prices_include_vat=incl_mode)

    # ── Build order ────────────────────────────────────────────────
    order_dt = timezone.make_aware(
        datetime(
            order_date.year,
            order_date.month,
            order_date.day,
            random.randint(7, 20),
            random.randint(0, 59),
        )
    )
    production_date = order_date - timedelta(days=ctx.lead_days)

    # Determine invoice_status for on_account orders
    invoice_status = ""
    if payment == "on_account":
        if status in ("completed", "cancelled"):
            invoice_status = "paid"
        elif status in ("processing", "ready_pickup", "ready_shipping"):
            invoice_status = "open"
        # pending: leave as "" (no invoice yet)

    # ~35% of orders get a remark
    notes = random.choice(_ORDER_REMARKS) if random.random() < 0.35 else ""

    order = Order(
        tenant=ctx.tenant,
        order_number=f"DEMO-{order_date.year}-{sequence_number:04d}",
        customer=customer,
        pickup_date=order_date,
        pickup_location=location if fulfilment == "pickup" else None,
        status=status,
        payment_method=payment,
        invoice_status=invoice_status,
        order_date=order_dt,
        total=order_total,
        total_tax=order_tax,
        fulfilment_type=fulfilment,
        production_date=production_date,
        is_seen=True,
        notes=notes,
        billing_company=customer.company_name,
        billing_name=customer.name,
        billing_email=customer.email,
        billing_phone=customer.phone,
        billing_address_1=addr.address_1 if addr else "",
        billing_postcode=addr.postcode if addr else "",
        billing_city=addr.city if addr else "",
        billing_country=addr.country if addr else "",
        billing_vat_id=customer.vat_id,
        billing_kvk_number=customer.kvk_number,
    )
    return order, lines


def get_next_demo_sequence(tenant: Tenant) -> int:
    """Get the next available DEMO- sequence number for this tenant.

    Alleen genummerde orders ("DEMO-2026-0042") tellen. Een vaste order als
    ``DEMO-BEVESTIGING`` sorteert alfabetisch hoger en liet de telling vroeger
    opnieuw bij 1 beginnen, waarna de cron op een dubbel ordernummer brak.
    """
    numbers = Order.objects.filter(
        tenant=tenant, order_number__regex=r"^DEMO-[0-9]{4}-[0-9]+$"
    ).values_list("order_number", flat=True)
    return max((int(n.rsplit("-", 1)[1]) for n in numbers if n), default=0) + 1
