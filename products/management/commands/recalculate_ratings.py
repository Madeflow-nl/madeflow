"""Recalculate Product.rating_score and rating_count from ProductRatings.

Useful for backfilling scores after deploying the post_save signal,
or as a periodic consistency check.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError

from core.models import Tenant
from products.models import Product
from products.signals import update_product_rating


class Command(BaseCommand):
    help = "Recalculate rating_score and rating_count for all products (optionally per tenant)."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--tenant",
            type=str,
            default=None,
            help="Tenant slug to scope the recalculation to a single tenant.",
        )

    def handle(self, *args: Any, **options: Any) -> str | None:
        tenant_slug: str | None = options["tenant"]

        qs = Product.objects.all()
        if tenant_slug is not None:
            try:
                tenant = Tenant.objects.get(slug=tenant_slug)
            except Tenant.DoesNotExist:
                raise CommandError(f"Tenant '{tenant_slug}' not found") from None
            qs = qs.for_tenant(tenant)
            self.stdout.write(f"Scoped to tenant {tenant.slug}: {tenant}")

        updated = 0
        for product in qs.iterator():
            update_product_rating(product)
            updated += 1

        self.stdout.write(self.style.SUCCESS(f"Recalculated ratings for {updated} product(s)."))
        return None
