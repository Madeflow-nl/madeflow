"""Maak de kleine versies (360 px WebP) van alle bestaande productfoto's.

Nieuwe uploads krijgen hun kleine versie al in ``Product.save()``; dit command
vult de foto's aan die van voor die tijd zijn. Idempotent: een bestaande,
actuele kleine versie blijft staan. Zie ``docs/features/snelle-productfotos.md``.

    python manage.py maak_kleine_fotos --dry-run
    python manage.py maak_kleine_fotos --tenant 1
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db.models import Q
from django.db.models.fields.files import FieldFile

from core.models import Tenant
from products.models import Product
from products.services import thumbnails

IMAGE_FIELDS = ("image", "image_secondary")


class Command(BaseCommand):
    help = "Maak kleine versies (360 px WebP) van bestaande productfoto's, per tenant."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=int, help="Alleen deze tenant (id).")
        parser.add_argument(
            "--dry-run", action="store_true", help="Alleen tellen, niets schrijven."
        )
        parser.add_argument(
            "--force", action="store_true", help="Ook bestaande kleine versies opnieuw maken."
        )

    def handle(self, *args: Any, **options: Any) -> None:
        tenants = Tenant.objects.order_by("pk")
        if options["tenant"] is not None:
            tenants = tenants.filter(pk=options["tenant"])
            if not tenants.exists():
                raise CommandError(f"Tenant {options['tenant']} bestaat niet.")
        dry_run: bool = options["dry_run"]
        force: bool = options["force"]
        if dry_run:
            self.stdout.write(self.style.WARNING("Dry-run: er wordt niets geschreven."))

        totaal = {"gemaakt": 0, "actueel": 0, "ontbreekt": 0, "mislukt": 0}
        for tenant in tenants:
            telling = self._tenant(tenant, dry_run=dry_run, force=force)
            for sleutel, aantal in telling.items():
                totaal[sleutel] += aantal
            self.stdout.write(
                f"Tenant {tenant.pk} ({tenant.name}): {telling['gemaakt']} te maken/gemaakt, "
                f"{telling['actueel']} al actueel, {telling['ontbreekt']} bestand ontbreekt, "
                f"{telling['mislukt']} mislukt."
            )
        werkwoord = "Te maken" if dry_run else "Gemaakt"
        self.stdout.write(
            self.style.SUCCESS(
                f"{werkwoord}: {totaal['gemaakt']}, al actueel: {totaal['actueel']}, "
                f"bestand ontbreekt: {totaal['ontbreekt']}, mislukt: {totaal['mislukt']}."
            )
        )

    def _tenant(self, tenant: Tenant, *, dry_run: bool, force: bool) -> dict[str, int]:
        """Loop de foto's van een tenant langs en tel wat er gebeurt."""
        telling = {"gemaakt": 0, "actueel": 0, "ontbreekt": 0, "mislukt": 0}
        met_foto = Q()
        for veld in IMAGE_FIELDS:
            met_foto |= ~Q(**{veld: ""}) & Q(**{f"{veld}__isnull": False})
        for product in Product.objects.for_tenant(tenant).filter(met_foto).order_by("pk"):
            for veld in IMAGE_FIELDS:
                field = getattr(product, veld)
                if not field:
                    continue
                telling[self._foto(product, veld, field, dry_run=dry_run, force=force)] += 1
        return telling

    def _foto(
        self, product: Product, veld: str, field: FieldFile, *, dry_run: bool, force: bool
    ) -> str:
        """Verwerk een foto; geeft 'gemaakt', 'actueel', 'ontbreekt' of 'mislukt'."""
        if not field.name or not field.storage.exists(field.name):
            self.stderr.write(f"  Product {product.pk} {veld}: bestand ontbreekt ({field.name}).")
            return "ontbreekt"
        if dry_run:
            nodig = force or not thumbnails.is_current(field)
            return "gemaakt" if nodig else "actueel"
        try:
            gemaakt = thumbnails.ensure_thumbnail(field, force=force)
        except (OSError, ValueError) as exc:
            self.stderr.write(f"  Product {product.pk} {veld}: mislukt ({exc}).")
            return "mislukt"
        return "gemaakt" if gemaakt else "actueel"
