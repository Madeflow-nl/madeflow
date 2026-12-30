"""Seed production test data for development."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import Tenant
from customers.models import Customer
from orders.models import PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from products.models import PriceCategory, Product, ProductPrice, VatCategory


class Command(BaseCommand):
    help = "Seed production test data: orders met diverse statussen en datums"

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--tenant-id",
            type=int,
            default=1,
            help="Tenant primary key (default: 1).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        self.stdout.write("Seeding production data...")

        # Ensure basics exist
        tenant = Tenant.objects.get(pk=options["tenant_id"])
        tenant.production_lead_days = 0
        tenant.save()

        vat, _ = VatCategory.objects.get_or_create(
            tenant=tenant, slug="hoog", defaults={"name": "Hoog", "rate": Decimal("0.2100")}
        )
        price_cat, _ = PriceCategory.objects.get_or_create(
            slug="retail", defaults={"name": "Retail", "display_incl_vat": True}
        )
        location, _ = PickupLocation.objects.get_or_create(
            name="Winkel", defaults={"type": "shop", "is_active": True}
        )
        customer, _ = Customer.objects.get_or_create(
            email="test@bakkerij.nl",
            defaults={"name": "Test Klant"},
        )

        # Products
        products = []
        product_data = [
            ("Desembrood", "DSM001", Decimal("6.50")),
            ("Croissant", "CRO001", Decimal("2.50")),
            ("Speculaas", "SPC001", Decimal("4.95")),
            ("Boerenbrood", "BOE001", Decimal("5.50")),
            ("Kaneelbroodje", "KAN001", Decimal("3.25")),
        ]
        for name, sku, price in product_data:
            product, _ = Product.objects.get_or_create(
                sku=sku,
                defaults={
                    "name": name,
                    "is_active": True,
                    "vat_category": vat,
                },
            )
            ProductPrice.objects.get_or_create(
                product=product,
                category=price_cat,
                defaults={"price": price},
            )
            products.append(product)

        today = timezone.localdate()

        # Orders for tomorrow (production today if lead_days=1, or tomorrow if lead_days=0)
        self._create_orders(
            customer=customer,
            location=location,
            products=products,
            pickup_date=today + timedelta(days=1),
            count=5,
            status="processing",
            tenant=tenant,
        )

        # Orders for day after tomorrow
        self._create_orders(
            customer=customer,
            location=location,
            products=products,
            pickup_date=today + timedelta(days=2),
            count=3,
            status="processing",
            tenant=tenant,
        )

        # A couple of ready orders for today
        self._create_orders(
            customer=customer,
            location=location,
            products=products[:2],
            pickup_date=today,
            count=2,
            status="ready_pickup",
            tenant=tenant,
        )

        # A completed order for yesterday
        self._create_orders(
            customer=customer,
            location=location,
            products=products[:3],
            pickup_date=today - timedelta(days=1),
            count=1,
            status="completed",
            tenant=tenant,
        )

        self.stdout.write(self.style.SUCCESS("Seeded: 11 orders, 5 products, across 4 dates"))

    def _create_orders(
        self,
        customer: Customer,
        location: PickupLocation,
        products: list[Product],
        pickup_date: date,
        count: int,
        status: str,
        tenant: Tenant,
    ) -> None:
        """Create orders using create_order service, then transition to target status."""
        import random

        from orders.services.order_settlement import CHOICE_CASH, settle
        from orders.services.order_status import OrderStatusService

        svc = OrderStatusService()

        for _i in range(count):
            # Pick 1-3 random products
            order_products = random.sample(products, min(random.randint(1, 3), len(products)))
            lines = [
                OrderLineInput(product_id=p.id, quantity=random.randint(1, 5))
                for p in order_products
            ]

            order, _ = create_order(
                customer=customer,
                lines=lines,
                fulfilment_type="pickup",
                payment_method="cod",
                pickup_date=pickup_date,
                pickup_location=location,
                tenant=tenant,
            )

            # Transition to target status if needed
            # cod orders start as processing
            if status == "ready_pickup":
                svc.transition(order, "ready_pickup", via="system", reason="seed data")
            elif status == "completed":
                svc.transition(order, "ready_pickup", via="system", reason="seed data")
                # Afrekenen bij afhalen rondt pas af als vaststaat hoe er is betaald.
                settle(order, CHOICE_CASH, actor=None)
                svc.transition(order, "completed", via="system", reason="seed data")
