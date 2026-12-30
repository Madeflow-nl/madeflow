"""Reset het sync-spoor van facturen voor een schone re-sync naar het boekhoudpakket.

Aanleiding: facturen die op `synced` staan met een `accounting_external_id` die
naar een niet-meer-bestaande externe factuur wijst (bv. na het verwijderen van
foute facturen in Moneybird). Dit command zet uitsluitend het sync-spoor terug
(`accounting_external_id=""`, status `pending`, attempts 0) zodat de bestaande
sync-flow ze opnieuw aanmaakt.

Veilig per ontwerp:
- `--tenant` is verplicht (geen ongescopede massa-reset).
- Dry-run is de default; schrijven vereist expliciet `--apply`.
- Alleen rijen met een echt sync-spoor (synced/failed/failed_permanent) worden
  geraakt; een `skipped` of al-`pending` factuur blijft ongemoeid.
- Inhoudelijke factuurvelden en het betaal-sync-spoor (`accounting_payment_*`)
  worden NOOIT aangeraakt.

Gebruik:
    python manage.py reset_accounting_sync --tenant mijn-bakkerij --synced-on 2026-06-01
    python manage.py reset_accounting_sync --tenant mijn-bakkerij --synced-on 2026-06-01 --apply
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db.models import QuerySet

from core.models import Tenant
from orders.models import Invoice

# Statussen die daadwerkelijk een sync-spoor hebben om te resetten.
_SYNCED_STATUSES = ["synced", "failed", "failed_permanent"]


class Command(BaseCommand):
    help = "Reset het sync-spoor van facturen (scoped, dry-run default) voor schone re-sync"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, required=True, help="Tenant-slug (verplicht)")
        parser.add_argument(
            "--synced-on",
            type=str,
            default="",
            help="Beperk tot facturen met deze accounting_synced_at-datum (YYYY-MM-DD)",
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Schrijf de reset weg. Zonder deze vlag draait het command dry-run.",
        )

    def handle(self, **options: Any) -> None:
        tenant_slug: str = options["tenant"]
        synced_on: str = options["synced_on"]
        apply: bool = options["apply"]

        try:
            tenant = Tenant.objects.get(slug=tenant_slug)
        except Tenant.DoesNotExist as err:
            raise CommandError(f"Tenant '{tenant_slug}' niet gevonden") from err

        invoices = self._scope(tenant, synced_on)
        count = invoices.count()

        if not apply:
            self.stdout.write(
                f"[dry-run] {count} factuur/facturen zouden gereset worden "
                f"(tenant={tenant_slug}). Gebruik --apply om te schrijven."
            )
            return

        invoices.update(
            accounting_external_id="",
            accounting_sync_status="pending",
            accounting_sync_attempts=0,
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"{count} factuur/facturen gereset naar pending (tenant={tenant_slug})"
            )
        )

    def _scope(self, tenant: Tenant, synced_on: str) -> QuerySet[Invoice]:
        """Bouw de queryset: tenant + sync-spoor + optioneel synced_at-datum."""
        invoices = Invoice.objects.filter(
            tenant=tenant, accounting_sync_status__in=_SYNCED_STATUSES
        )
        if synced_on:
            try:
                target = date.fromisoformat(synced_on)
            except ValueError as err:
                raise CommandError(f"Ongeldige datum '{synced_on}' (verwacht YYYY-MM-DD)") from err
            invoices = invoices.filter(accounting_synced_at__date=target)
        return invoices
