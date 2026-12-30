"""Herbouw de Moneybird sales-btw-mapping voor reeds-gekoppelde tenants.

Reeds-gekoppelde tenants hebben mogelijk een foute opgeslagen `tax_rates`-mapping
(purchase-ids, of percentage-sleutels die op het verkeerde tarief wezen — zie
`docs/features/moneybird-btw-mapping-fix.md`). Dit command haalt de tarieven
opnieuw op en overschrijft de mapping sales-only, zonder her-koppelen.

Idempotent: een tweede run zonder API-wijziging laat de mapping ongemoeid.
Fail-closed: een API-fout of een lege sales-mapping laat die tenant ongewijzigd
(geen halve overschrijving).

Gebruik:
    python manage.py rebuild_moneybird_tax_rates --tenant mijn-bakkerij --dry-run
    python manage.py rebuild_moneybird_tax_rates --tenant mijn-bakkerij
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from core.exceptions import AccountingSyncError
from core.logging import get_logger
from orders.models import AccountingConfig
from orders.services.accounting_tax_setup import build_sales_tax_rate_map
from orders.services.providers.moneybird import _api_url, _get_headers, _request_with_retry

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Herbouw de Moneybird sales-btw-mapping voor bestaande koppelingen (idempotent)"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, default="", help="Beperk tot deze tenant-slug")
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Toon de wijzigingen zonder de mapping te schrijven",
        )

    def handle(self, **options: Any) -> None:
        tenant_slug: str = options["tenant"]
        dry_run: bool = options["dry_run"]

        configs = AccountingConfig.objects.filter(
            provider="moneybird", is_active=True
        ).select_related("tenant")
        if tenant_slug:
            configs = configs.filter(tenant__slug=tenant_slug)

        updated = 0
        for config in configs:
            slug = config.tenant.slug
            try:
                new_map = self._fetch_sales_map(config)
            except AccountingSyncError as exc:
                logger.warning("rebuild_tax_rates_skip", extra={"tenant": slug, "error": str(exc)})
                self.stdout.write(self.style.WARNING(f"  {slug}: overgeslagen ({exc})"))
                continue

            old_map = (config.credentials or {}).get("tax_rates", {})
            if new_map == old_map:
                self.stdout.write(f"  {slug}: ongewijzigd")
                continue

            if dry_run:
                self.stdout.write(f"  {slug}: zou wijzigen {old_map} -> {new_map}")
                continue

            creds = config.credentials or {}
            creds["tax_rates"] = new_map
            config.credentials = creds
            config.save(update_fields=["credentials"])
            updated += 1
            self.stdout.write(self.style.SUCCESS(f"  {slug}: bijgewerkt -> {new_map}"))

        self.stdout.write(self.style.SUCCESS(f"Klaar: {updated} bijgewerkt"))

    def _fetch_sales_map(self, config: AccountingConfig) -> dict[str, str]:
        """Haal `tax_rates.json` op en bouw de sales-only mapping.

        Fail-closed: een non-200 response of een lege sales-mapping levert een
        `AccountingSyncError`, zodat de caller deze tenant overslaat in plaats van
        een bestaande mapping met niets te overschrijven.
        """
        headers = _get_headers(config)
        resp = _request_with_retry("GET", _api_url(config, "tax_rates.json"), headers)
        if resp.status_code != 200:
            raise AccountingSyncError(f"Moneybird tax_rates ophalen mislukt: {resp.status_code}")
        new_map = build_sales_tax_rate_map(resp.json())
        if not new_map:
            raise AccountingSyncError("Geen sales-tarieven in Moneybird-response")
        return new_map
