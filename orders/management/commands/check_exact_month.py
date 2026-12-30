"""Management command: eindtoets per maand voor Exact Online.

Alleen lezen, niets corrigeren. Zie ``orders/services/providers/exact_month_check.py``.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.models import Tenant


def _month(value: str) -> date:
    try:
        return date.fromisoformat(f"{value}-01")
    except ValueError as exc:
        raise CommandError("Geef de maand als JJJJ-MM, bijvoorbeeld 2027-02.") from exc


class Command(BaseCommand):
    help = "Leg één maand van de boekingenlijst naast het dagboek in Exact Online"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, required=True, help="Slug van de bakkerij")
        parser.add_argument("--maand", type=str, required=True, help="Maand als JJJJ-MM")

    def handle(self, *args: Any, **options: Any) -> None:
        from orders.models import AccountingConfig
        from orders.services.providers.exact_month_check import NOT_RUN, check_month

        month = _month(options["maand"])
        tenant = Tenant.objects.filter(slug=options["tenant"]).first()
        if tenant is None:
            raise CommandError(f"Geen bakkerij met slug {options['tenant']}")
        config = AccountingConfig.objects.filter(tenant=tenant, provider="exact").first()
        if config is None:
            raise CommandError(f"{tenant.slug} is niet aan Exact Online gekoppeld.")
        try:
            check = check_month(config, month)
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f"{tenant.slug} {month:%Y-%m}: {check.status}")
        for line in check.lines:
            self.stdout.write(f"  - {line}")
        if check.status == NOT_RUN:
            raise CommandError("De eindtoets is niet uitgevoerd.")
