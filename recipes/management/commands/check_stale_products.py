"""
Management command to detect stale products and create alerts.

Usage:
    python manage.py check_stale_products              # all tenants
    python manage.py check_stale_products --tenant demo # single tenant by slug
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.models import Tenant
from recipes.models import Recipe
from recipes.services.sync_detection import check_stale_products, create_stale_alerts


class Command(BaseCommand):
    help = "Check all recipes for stale products and create alerts."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--tenant",
            type=str,
            default=None,
            help="Tenant slug to check (default: all tenants).",
        )

    def handle(self, *args: object, **options: object) -> None:
        tenant_slug: str | None = options["tenant"]  # type: ignore[assignment]

        if tenant_slug:
            try:
                tenants = [Tenant.objects.get(slug=tenant_slug)]
            except Tenant.DoesNotExist as err:
                raise CommandError(f"Tenant '{tenant_slug}' not found.") from err
        else:
            tenants = list(Tenant.objects.all())

        total_alerts = 0
        for tenant in tenants:
            recipes = Recipe.objects.filter(tenant=tenant, is_active=True)
            for recipe in recipes:
                stale = check_stale_products(recipe)
                if stale:
                    created = create_stale_alerts(recipe, stale, tenant)
                    total_alerts += created
                    if created:
                        self.stdout.write(
                            f"  [{tenant.slug}] {recipe.name}: "
                            f"{len(stale)} stale product(s), alert created"
                        )

        self.stdout.write(self.style.SUCCESS(f"Done. {total_alerts} alert(s) created."))
