"""Voeg dubbele BTW-categorieen (zelfde tarief) per tenant samen.

Achtergrond: oudere accounts kregen via twee code-paden een tweede set
BTW-categorieen ("Laag 9%" naast "Laag"), waardoor elk tarief dubbel in de
keuzelijst stond. De oorzaak is gedicht in onboarding/services.py; dit commando
ruimt bestaande accounts op. Standaard dry-run; pas met --apply voert het door.
Zie docs/features/btw-categorie-duplicaten.md.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.db import transaction

from core.models import Tenant
from products.models import Product, VatCategory

# Slugs die we als "blijver" verkiezen (gelijk aan create_tenant/tenant_service).
CANONICAL_SLUGS = ("laag", "hoog", "vrijgesteld", "geen-btw", "vrij")


class Command(BaseCommand):
    help = (
        "Voeg dubbele BTW-categorieen (zelfde tarief) per tenant samen: producten "
        "verhuizen naar de blijvende categorie, de lege duplicaat wordt verwijderd. "
        "Standaard dry-run; gebruik --apply om door te voeren."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Voer de samenvoeging echt uit (zonder deze vlag: alleen rapporteren).",
        )
        parser.add_argument(
            "--tenant-id",
            type=int,
            default=None,
            help="Beperk tot 1 tenant (pk). Standaard: alle tenants.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        apply: bool = options["apply"]
        tenant_id: int | None = options["tenant_id"]

        tenants = Tenant.objects.all()
        if tenant_id is not None:
            tenants = tenants.filter(pk=tenant_id)

        self.stdout.write(f"=== dedup_vat_categories ({'APPLY' if apply else 'DRY-RUN'}) ===")
        total_moved = 0
        total_dups = 0
        for tenant in tenants.order_by("slug"):
            moved, dups = self._process_tenant(tenant, apply)
            total_moved += moved
            total_dups += dups

        verb = "verwijderd" if apply else "te verwijderen"
        self.stdout.write(
            f"\nTotaal: {total_moved} producten verplaatst, {total_dups} duplicaten {verb}."
        )
        if not apply and total_dups:
            self.stdout.write("Dit was een dry-run. Draai met --apply om door te voeren.")

    def _process_tenant(self, tenant: Tenant, apply: bool) -> tuple[int, int]:
        """Verwerk 1 tenant. Returnt (producten_verplaatst, duplicaten_verwerkt)."""
        moved = 0
        dups = 0
        for rate, cats in self._duplicate_groups(tenant):
            canonical = self._pick_canonical(cats)
            duplicates = [c for c in cats if c.pk != canonical.pk]
            self.stdout.write(f"\nTENANT {tenant.slug}  tarief {rate}:  blijver={canonical.slug!r}")
            for dup in duplicates:
                count = Product.objects.filter(vat_category=dup).count()
                self.stdout.write(
                    f"   {dup.slug!r} ({dup.name}) -> {canonical.slug!r}: {count} producten"
                )
                if apply:
                    self._merge(dup, canonical)
                moved += count
                dups += 1
        return moved, dups

    @staticmethod
    def _merge(dup: VatCategory, canonical: VatCategory) -> None:
        with transaction.atomic():
            Product.objects.filter(vat_category=dup).update(vat_category=canonical)
            dup.delete()

    @staticmethod
    def _duplicate_groups(tenant: Tenant) -> list[tuple[Decimal, list[VatCategory]]]:
        by_rate: dict[Decimal, list[VatCategory]] = defaultdict(list)
        for vc in VatCategory.objects.filter(tenant=tenant):
            by_rate[vc.rate].append(vc)
        return [(rate, cats) for rate, cats in by_rate.items() if len(cats) > 1]

    @staticmethod
    def _pick_canonical(cats: list[VatCategory]) -> VatCategory:
        """Kies de blijver: voorkeurs-slug, anders de categorie met de meeste producten."""
        for slug in CANONICAL_SLUGS:
            for cat in cats:
                if cat.slug == slug:
                    return cat
        return max(
            cats,
            key=lambda c: (Product.objects.filter(vat_category=c).count(), -c.pk),
        )
