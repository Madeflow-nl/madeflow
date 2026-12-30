"""Wipe alle recepten-data van één tenant en herlaad de golden recipes.

Bedoeld voor de feature-server test-tenant om een voorspelbare, schone
staat te krijgen voor handmatig/Playwright testen. Draait in één
transaction zodat gedeeltelijke wipes bij een fout teruggedraaid worden.

Veiligheidseisen:
  * `--confirm` moet exact de tenant.name matchen (fail-closed)
  * `--dry-run` toont wat gewipet zou worden zonder aan te raken
  * Blokkade op beschermde slugs uit settings.RECIPE_RESET_PROTECTED_SLUGS

Scope van de wipe (in deze volgorde, binnen één transaction):
  1. RecipeComposition (parent + child FKs via Recipe cascade)
  2. RecipeIngredient
  3. PreparationStep
  4. Recipe (incl. sub-recepten / voorbereidingen / afwerkingen)
  5. RecipeCategory (per tenant, mag leeg)
  6. Ingredient (per tenant — nodig omdat nutrition-data in golden-export
     anders is dan wat er al staat)

Gebruik:
    python manage.py reset_tenant_recipes --tenant-id 2 --confirm "Test Bakker (feature)"
    python manage.py reset_tenant_recipes --tenant-id 2 --confirm "..." --dry-run
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.models import Tenant
from recipes.management.commands.load_golden_recipes import load_golden_recipes
from recipes.models import (
    Ingredient,
    PreparationStep,
    Recipe,
    RecipeCategory,
    RecipeComposition,
    RecipeIngredient,
)

if TYPE_CHECKING:
    from django.core.management.base import CommandParser


class Command(BaseCommand):
    help = "Wipe tenant's recepten + herlaad golden recipes (safety: --confirm verplicht)"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--tenant-id",
            type=int,
            required=True,
            help="Tenant ID waarvan recepten gewiped worden",
        )
        parser.add_argument(
            "--confirm",
            type=str,
            required=True,
            help="Exacte tenant.name ter bevestiging (fail-closed)",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Toon wat gewipet zou worden zonder aan te raken",
        )
        parser.add_argument(
            "--skip-seed",
            action="store_true",
            help="Alleen wipen, niet seeden met golden recipes",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        tenant_id = options["tenant_id"]
        confirm = options["confirm"]
        dry_run = options["dry_run"]
        skip_seed = options["skip_seed"]

        try:
            tenant = Tenant.objects.get(pk=tenant_id)
        except Tenant.DoesNotExist as exc:
            raise CommandError(f"Tenant #{tenant_id} bestaat niet") from exc

        protected = settings.RECIPE_RESET_PROTECTED_SLUGS
        if tenant.slug in protected:
            raise CommandError(
                f"Tenant '{tenant.slug}' staat in de blokkade-lijst ({protected}). "
                f"Dit command mag NOOIT draaien op productie-tenants."
            )

        if tenant.name != confirm:
            raise CommandError(
                f"--confirm match niet. Verwacht: '{tenant.name}'. "
                f"Gekregen: '{confirm}'. Typ de exacte tenant-naam om te bevestigen."
            )

        # Tellingen vóór wipe voor rapportage
        counts = {
            "compositions": RecipeComposition.objects.filter(parent_recipe__tenant=tenant).count(),
            "recipe_ingredients": RecipeIngredient.objects.filter(recipe__tenant=tenant).count(),
            "preparation_steps": PreparationStep.objects.filter(recipe__tenant=tenant).count(),
            "recipes": Recipe.objects.filter(tenant=tenant).count(),
            "categories": RecipeCategory.objects.filter(tenant=tenant).count(),
            "ingredients": Ingredient.objects.filter(tenant=tenant).count(),
        }

        self.stdout.write(
            self.style.WARNING(f"Tenant: {tenant.name} (id={tenant.id}, slug={tenant.slug})")
        )
        self.stdout.write("Te wipen:")
        for key, value in counts.items():
            self.stdout.write(f"  {key}: {value}")

        if dry_run:
            self.stdout.write(self.style.SUCCESS("DRY RUN — niks gewijzigd"))
            return

        with transaction.atomic():
            RecipeComposition.objects.filter(parent_recipe__tenant=tenant).delete()
            RecipeIngredient.objects.filter(recipe__tenant=tenant).delete()
            PreparationStep.objects.filter(recipe__tenant=tenant).delete()
            Recipe.objects.filter(tenant=tenant).delete()
            RecipeCategory.objects.filter(tenant=tenant).delete()
            Ingredient.objects.filter(tenant=tenant).delete()

            if skip_seed:
                self.stdout.write(self.style.SUCCESS("Wipe voltooid (seed overgeslagen)"))
                return

            result = load_golden_recipes(tenant)

        self.stdout.write(self.style.SUCCESS("Wipe + seed voltooid"))
        self.stdout.write(
            f"Geladen: {result['ingredients']} ingrediënten, "
            f"{result['categories']} categorieën, "
            f"{result['recipes']} recepten, "
            f"{result['compositions']} composities"
        )
