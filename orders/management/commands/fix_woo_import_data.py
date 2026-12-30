"""Repareer bestaande WooCommerce import-data voor een tenant.

Dekt twee bugs uit eerdere versies van import_woo_data.py:

1. Duplicate Products — imports maakten een nieuwe archived Product aan
   ook als er al een actief Product met zelfde naam/SKU bestond. Dit
   command verplaatst OrderLines van archived imports naar de actieve
   naamgenoot waar die bestaat. Archived Products worden niet verwijderd
   (kunnen nog via andere FK-refs in gebruik zijn); ze blijven als lege
   residue staan.

2. tax_rate als percentage — imports sloegen tax_rate op als ~9.0 in
   plaats van 0.09. Dit command normaliseert alle imported OrderLines
   waar tax_rate > 1 (de marker voor "per ongeluk percentage"). Nieuwe
   waarde komt uit product.vat_category.rate als beschikbaar, anders
   tax_rate / 100.

Default is dry-run: alleen rapporteren. Gebruik ``--apply`` om daadwerkelijk
te schrijven.
"""

from __future__ import annotations

from argparse import ArgumentParser
from decimal import Decimal
from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.models import Tenant
from orders.models import OrderLine
from products.models import Product

PERCENTAGE_THRESHOLD = Decimal("1")


class Command(BaseCommand):
    help = (
        "Repareer bestaande WooCommerce import-data: verplaats OrderLines "
        "naar actieve Products en normaliseer tax_rate van percentage naar decimaal."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--tenant",
            type=str,
            required=True,
            help="Tenant slug (bijv. 'mijn-bakkerij')",
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Schrijf wijzigingen naar de database. Zonder deze vlag is het een dry-run.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        tenant_slug: str = options["tenant"]
        apply_changes: bool = options["apply"]

        try:
            tenant = Tenant.objects.get(slug=tenant_slug)
        except Tenant.DoesNotExist as err:
            raise CommandError(f"Tenant '{tenant_slug}' not found") from err

        mode = "APPLY" if apply_changes else "DRY-RUN"
        self.stdout.write(
            self.style.MIGRATE_HEADING(
                f"fix_woo_import_data voor tenant '{tenant.name}' ({tenant.slug}) — {mode}"
            )
        )

        with transaction.atomic():
            sid = transaction.savepoint()

            remap_stats = self._remap_orderlines_to_active_products(tenant, apply_changes)
            tax_stats = self._normalize_tax_rates(tenant, apply_changes)

            if not apply_changes:
                transaction.savepoint_rollback(sid)
            else:
                transaction.savepoint_commit(sid)

        self._print_summary(remap_stats, tax_stats, apply_changes)

    # ------------------------------------------------------------------
    # Stap A: Verplaats OrderLines naar actieve naamgenoot
    # ------------------------------------------------------------------
    def _remap_orderlines_to_active_products(
        self, tenant: Tenant, apply_changes: bool
    ) -> dict[str, int]:
        """Verplaats imported OrderLines van archived product naar actief naamgenoot."""
        # Verzamel alle archived Products die een actieve naamgenoot hebben
        archived_products = Product.objects.filter(tenant=tenant, is_archived=True)
        remapped_lines = 0
        remapped_products = 0
        skipped_no_active_twin = 0

        for archived in archived_products:
            active_twin = (
                Product.objects.filter(tenant=tenant, is_archived=False, name=archived.name)
                .exclude(pk=archived.pk)
                .first()
            )
            if active_twin is None:
                skipped_no_active_twin += 1
                continue

            # Alleen imported OrderLines verplaatsen — handmatig/eigen lines die
            # ooit naar archived zouden wijzen blijven met rust.
            imported_lines = OrderLine.objects.filter(
                order__tenant=tenant,
                order__import_reference__startswith="woo:",
                product=archived,
            )
            count = imported_lines.count()
            if count == 0:
                continue

            self.stdout.write(
                f"  Verplaats {count} OrderLines: '{archived.name}' "
                f"archived pk={archived.pk} → actief pk={active_twin.pk}"
            )
            if apply_changes:
                imported_lines.update(product=active_twin)
            remapped_lines += count
            remapped_products += 1

        return {
            "remapped_lines": remapped_lines,
            "remapped_products": remapped_products,
            "archived_without_active_twin": skipped_no_active_twin,
        }

    # ------------------------------------------------------------------
    # Stap B: Normaliseer tax_rate van percentage naar decimaal
    # ------------------------------------------------------------------
    def _normalize_tax_rates(self, tenant: Tenant, apply_changes: bool) -> dict[str, int]:
        """Zet tax_rate > 1 (per ongeluk percentage) terug naar decimaal."""
        affected = (
            OrderLine.objects.filter(
                order__tenant=tenant,
                order__import_reference__startswith="woo:",
                tax_rate__gt=PERCENTAGE_THRESHOLD,
            )
            .select_related("product__vat_category")
            .order_by("id")
        )

        total = affected.count()
        from_vat_category = 0
        from_division = 0

        self.stdout.write(f"  {total} imported OrderLines met tax_rate > 1 (percentage-bug)")

        for ol in affected.iterator():
            old_rate = ol.tax_rate or Decimal("0")
            if ol.product is not None and ol.product.vat_category is not None:
                new_rate = ol.product.vat_category.rate
                from_vat_category += 1
            else:
                new_rate = (old_rate / Decimal("100")).quantize(Decimal("0.0001"))
                from_division += 1

            if apply_changes:
                ol.tax_rate = new_rate
                ol.save(update_fields=["tax_rate"])

        return {
            "normalized_total": total,
            "via_vat_category": from_vat_category,
            "via_division": from_division,
        }

    # ------------------------------------------------------------------
    # Summary output
    # ------------------------------------------------------------------
    def _print_summary(
        self,
        remap_stats: dict[str, int],
        tax_stats: dict[str, int],
        apply_changes: bool,
    ) -> None:
        self.stdout.write("")
        self.stdout.write(self.style.MIGRATE_HEADING("Samenvatting"))
        self.stdout.write(
            f"  Product remap: {remap_stats['remapped_lines']} OrderLines verplaatst "
            f"over {remap_stats['remapped_products']} archived→actief paren."
        )
        self.stdout.write(
            f"  Archived Products zonder actieve naamgenoot: "
            f"{remap_stats['archived_without_active_twin']} (niet aangeraakt)."
        )
        self.stdout.write(
            f"  tax_rate normalisatie: {tax_stats['normalized_total']} OrderLines "
            f"(via vat_category: {tax_stats['via_vat_category']}, "
            f"via /100 fallback: {tax_stats['via_division']})"
        )
        if apply_changes:
            self.stdout.write(self.style.SUCCESS("Wijzigingen opgeslagen."))
        else:
            self.stdout.write(
                self.style.WARNING(
                    "DRY-RUN: geen wijzigingen opgeslagen. Gebruik --apply om uit te voeren."
                )
            )
