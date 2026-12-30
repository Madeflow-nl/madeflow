"""Normaliseer allergeen-codes op Ingredient EN Product naar EU-codes.

Gebruikt de gedeelde ``core.allergen_service.normalize_allergens`` zodat
command, import en het model-vangnet (Product.save) dezelfde mapping delen.

- Ingredient: ``drop_unknown=False`` - onbekende termen blijven staan en
  worden als unmapped gelogd (bestaand gedrag, niet wijzigen).
- Product: ``drop_unknown=True`` - niet-allergenen (bv. "kaneel") worden
  gedropt, anders blijft de serializer-400 bij bewerken staan.

Idempotent. Bij tweede run blijft alles ongemoeid. Tenant-onafhankelijk:
loopt over alle rijen van beide modellen.

Gebruik:
    python manage.py fix_allergen_codes --dry-run
    python manage.py fix_allergen_codes
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.core.management.base import BaseCommand
from django.db import transaction

from core.allergen_service import normalize_allergens
from core.constants import EU_ALLERGEN_CODES
from products.models import Product
from recipes.models import Ingredient

if TYPE_CHECKING:
    from django.core.management.base import CommandParser

# (pk, naam, oud, nieuw)
_Change = tuple[int, str, list[str], list[str]]


class Command(BaseCommand):
    help = "Normaliseer allergeen-codes op Ingredient en Product naar EU-codes."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Toon wat gewijzigd zou worden zonder de DB aan te raken.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        dry_run: bool = options["dry_run"]

        unmapped: set[str] = set()

        ingredient_changes = self._collect_changes(
            Ingredient.objects.all(), drop_unknown=False, unmapped=unmapped
        )
        product_changes = self._collect_changes(
            Product.objects.all(), drop_unknown=True, unmapped=unmapped
        )

        self._report("Ingredient", ingredient_changes)
        self._report("Product", product_changes)

        if unmapped:
            self.stdout.write(
                self.style.WARNING(
                    f"Onbekende codes na mapping (gedropt/behouden): {sorted(unmapped)}"
                )
            )

        if dry_run:
            self.stdout.write(self.style.SUCCESS("Dry-run klaar, geen wijzigingen."))
            return

        if not ingredient_changes and not product_changes:
            self.stdout.write(self.style.SUCCESS("Niets te wijzigen."))
            return

        with transaction.atomic():
            for pk, _name, _old, new in ingredient_changes:
                Ingredient.objects.filter(pk=pk).update(allergens=new)
            for pk, _name, _old, new in product_changes:
                Product.objects.filter(pk=pk).update(allergens=new)

        total = len(ingredient_changes) + len(product_changes)
        self.stdout.write(self.style.SUCCESS(f"{total} rijen bijgewerkt."))

    def _collect_changes(
        self,
        queryset: Any,
        *,
        drop_unknown: bool,
        unmapped: set[str],
    ) -> list[_Change]:
        """Verzamel te wijzigen rijen en registreer onbekende codes."""
        changes: list[_Change] = []
        for row in queryset:
            old: list[str] = list(row.allergens or [])
            new = normalize_allergens(old, drop_unknown=drop_unknown)
            unmapped.update(c for c in new if c not in EU_ALLERGEN_CODES)
            if new != old:
                changes.append((row.pk, row.name, old, new))
        return changes

    def _report(self, label: str, changes: list[_Change]) -> None:
        self.stdout.write(f"{label} - te wijzigen: {len(changes)} rijen")
        for pk, name, old, new in changes:
            self.stdout.write(f"  [{pk}] {name}: {old} -> {new}")
