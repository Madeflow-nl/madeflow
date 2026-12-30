"""Kleine fictieve bedrijfsflow via bestaande modellen en factuurlogica."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from core.models import Tenant
from core.services._fictieve_demo_catalog import DemoCatalog
from customers.models import Address, Customer
from orders.models import Invoice, Order, OrderLine, PickupLocation
from orders.services.invoice_service import create_invoice_for_order
from payments.models import Payment
from pricing.utils import price_excl_to_incl
from pricing.vat import compute_totals
from production.models import ProductionBatch, StockProduction
from products.models import PriceCategory, Product, ProductPrice

# audit: geen gebruikersactie - interne datasethelper; orchestrator logt de volledige vulling.


@transaction.atomic
def _seed_business(tenant: Tenant, catalog: DemoCatalog) -> Invoice:
    retail = _seed_customer(tenant, catalog.retail, business=False)
    business = _seed_customer(tenant, catalog.business, business=True)
    location = PickupLocation.objects.create(
        tenant=tenant,
        name="Voorbeeldwinkel (fictief)",
        type="shop",
        address="Demostraat 1, Voorbeeldstad (geen bezoekadres)",
    )
    today = timezone.localdate()
    completed = _seed_order(
        retail, location, catalog.products, 1, today - timedelta(days=1), "completed", (2, 4, 1)
    )
    _seed_order(
        retail, location, catalog.products, 2, today + timedelta(days=1), "processing", (3, 6, 2)
    )
    _seed_order(
        business, location, catalog.products, 3, today - timedelta(days=1), "completed", (10, 20, 5)
    )
    ProductionBatch.objects.create(
        tenant=tenant, pickup_location=location, pickup_date=today + timedelta(days=1)
    )
    StockProduction.objects.create(
        tenant=tenant,
        product=catalog.products[0],
        production_date=today + timedelta(days=1),
        quantity=2,
        note="Fictief voorbeeld: extra boven de bestellingen.",
    )
    completed.payment_method = "contant"
    completed.save(update_fields=["payment_method"])
    Payment.objects.create(
        order=completed,
        status="paid",
        method="contant",
        amount=completed.total,
        paid_at=timezone.now(),
    )
    invoice = create_invoice_for_order(completed, tenant)
    invoice.is_paid = True
    invoice.paid_at = timezone.now()
    invoice.save(update_fields=["is_paid", "paid_at"])
    return invoice


def _seed_customer(tenant: Tenant, category: PriceCategory, *, business: bool) -> Customer:
    customer = Customer.objects.create(
        tenant=tenant,
        name="Demoklant Zakelijk" if business else "Demoklant Particulier",
        email="zakelijk@example.invalid" if business else "particulier@example.invalid",
        company_name="Voorbeeldzaak (fictief)" if business else "",
        price_category=category,
        note="Volledig fictieve voorbeeldklant.",
        baking_reminder_enabled=False,
        review_request_enabled=False,
        monthly_update_enabled=False,
    )
    Address.objects.create(
        customer=customer,
        kind="billing",
        first_name="Demoklant",
        last_name="Voorbeeld",
        address_1="Fictieve straat 2",
        postcode="DEMO",
        city="Voorbeeldstad",
        country="NL",
    )
    return customer


def _seed_order(
    customer: Customer,
    location: PickupLocation,
    products: tuple[Product, ...],
    number: int,
    day: date,
    status: str,
    quantities: tuple[int, ...],
) -> Order:
    category = customer.price_category
    order = Order.objects.create(
        tenant=customer.tenant,
        customer=customer,
        order_number=f"DEMO-FICTIEF-{number:03d}",
        order_date=timezone.now() - timedelta(days=2),
        status=status,
        payment_method="cod" if category.display_incl_vat else "on_account",
        pickup_date=day,
        production_date=day,
        pickup_location=location,
        total=Decimal("0"),
        total_tax=Decimal("0"),
        billing_name=customer.name,
        billing_email=customer.email,
        billing_company=customer.company_name,
        billing_address_1="Fictieve straat 2",
        billing_postcode="DEMO",
        billing_city="Voorbeeldstad",
        notes="Fictieve voorbeeldbestelling; niet uitvoeren of verzenden.",
    )
    for product, quantity in zip(products, quantities, strict=True):
        _seed_line(order, product, category, quantity)
    order.recalculate_totals()
    return order


def _seed_line(order: Order, product: Product, category: PriceCategory, quantity: int) -> None:
    price = ProductPrice.objects.get(product=product, category=category).price
    assert product.vat_category is not None
    rate = product.vat_category.rate
    incl = price_excl_to_incl(price, rate) if category.display_incl_vat else None
    amount = (incl if incl is not None else price) * quantity
    excl, tax, _ = compute_totals([(amount, rate)], prices_include_vat=category.display_incl_vat)
    OrderLine.objects.create(
        order=order,
        product=product,
        quantity=quantity,
        unit_price=price,
        unit_price_incl=incl,
        total_price=excl,
        total_tax=tax,
        tax_rate=rate,
    )
