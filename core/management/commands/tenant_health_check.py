"""Management command to check tenant data integrity."""

from __future__ import annotations

import sys
from typing import Any

from django.core.management.base import BaseCommand
from django.db.models import Count, F, Q

from accounts.models import CustomerAccount
from alerts.models import Alert
from branding.models import BrandKit, ShowcaseCard
from customers.models import Customer
from orders.models import DashboardVisit, Invoice, InvoiceCounter, Order, PickupLocation
from production.models import StockProduction
from products.models import PriceCategory, Product, ProductCategory, ProductPrice
from recipes.models import Ingredient, Recipe, RecipeCategory
from shop.models import FaqItem


class Command(BaseCommand):
    help = "Check tenant data integrity: NULL tenants and cross-tenant references."

    def handle(self, *args: Any, **options: Any) -> str | None:
        problems = 0

        self.stdout.write("\n=== Tenant Health Check ===\n")

        # --- Per-model NULL and count checks ---
        self.stdout.write("\n--- Records per tenant (NULL check) ---\n")
        self.stdout.write(f"{'Model':<30} {'Tenant':<20} {'Count':>8}")
        self.stdout.write("-" * 60)

        tenant_models: list[tuple[str, Any]] = [
            ("Alert", Alert),
            ("BrandKit", BrandKit),
            ("Customer", Customer),
            ("CustomerAccount", CustomerAccount),
            ("DashboardVisit", DashboardVisit),
            ("FaqItem", FaqItem),
            ("Ingredient", Ingredient),
            ("Invoice", Invoice),
            ("InvoiceCounter", InvoiceCounter),
            ("Order", Order),
            ("PickupLocation", PickupLocation),
            ("PriceCategory", PriceCategory),
            ("Product", Product),
            ("ProductCategory", ProductCategory),
            ("Recipe", Recipe),
            ("RecipeCategory", RecipeCategory),
            ("ShowcaseCard", ShowcaseCard),
            ("StockProduction", StockProduction),
        ]

        for label, model in tenant_models:
            rows = (
                model.objects.values(tenant_slug=F("tenant__slug"))
                .annotate(cnt=Count("pk"))
                .order_by("tenant_slug")
            )
            for row in rows:
                slug = row["tenant_slug"] or "NULL"
                self.stdout.write(f"{label:<30} {slug:<20} {row['cnt']:>8}")

            null_count = model.objects.filter(tenant__isnull=True).count()
            if null_count > 0:
                self.stderr.write(
                    self.style.ERROR(
                        f"  PROBLEM: {label} has {null_count} records with NULL tenant"
                    )
                )
                problems += null_count

        # --- Cross-tenant checks ---
        self.stdout.write("\n--- Cross-tenant reference checks ---\n")

        cross_checks: list[tuple[str, Any, Q]] = [
            (
                "Order.customer.tenant != Order.tenant",
                Order,
                ~Q(customer__tenant=F("tenant")),
            ),
            (
                "Order.pickup_location.tenant != Order.tenant",
                Order,
                Q(pickup_location__isnull=False) & ~Q(pickup_location__tenant=F("tenant")),
            ),
            (
                "ProductPrice.product.tenant != ProductPrice.category.tenant",
                ProductPrice,
                ~Q(product__tenant=F("category__tenant")),
            ),
            (
                "Customer.price_category.tenant != Customer.tenant",
                Customer,
                ~Q(price_category__tenant=F("tenant")),
            ),
            (
                "CustomerAccount.customer.tenant != CustomerAccount.tenant",
                CustomerAccount,
                ~Q(customer__tenant=F("tenant")),
            ),
            (
                "StockProduction.product.tenant != StockProduction.tenant",
                StockProduction,
                ~Q(product__tenant=F("tenant")),
            ),
            (
                "Recipe.category.tenant != Recipe.tenant",
                Recipe,
                Q(category__isnull=False) & ~Q(category__tenant=F("tenant")),
            ),
        ]

        for description, model, condition in cross_checks:
            bad_count = model.objects.filter(condition).count()
            if bad_count > 0:
                self.stderr.write(
                    self.style.ERROR(f"  PROBLEM: {description} — {bad_count} records")
                )
                problems += bad_count
            else:
                self.stdout.write(self.style.SUCCESS(f"  OK: {description}"))

        # --- Summary ---
        self.stdout.write("")
        if problems > 0:
            self.stderr.write(self.style.ERROR(f"FAILED: {problems} problem(s) found."))
            sys.exit(1)
        self.stdout.write(self.style.SUCCESS("ALL OK: No problems found."))
        return None
