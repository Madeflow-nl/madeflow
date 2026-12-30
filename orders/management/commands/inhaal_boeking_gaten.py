"""Management command: gemiste omzet alsnog boeken, na een proefstand.

Zonder ``--uitvoeren`` alleen de lijst van wat er zou gebeuren; er wijzigt niets.
Met ``--uitvoeren`` wordt precies die lijst uitgevoerd. Het boekhoudpakket krijgt
de boekingen daarna via de gewone nachtrun. Zie
docs/features/afrekenkeuze-bij-afronden.md.
"""

# audit: geen gebruikersactie - de service schrijft zelf het activiteitenlog

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.utils import timezone

from core.models import Tenant
from orders.services.accounting_catchup import CatchupPlan, build_plan, execute


def _numbers(value: str | None) -> list[str]:
    return [part.strip() for part in (value or "").split(",") if part.strip()]


class Command(BaseCommand):
    help = "Inhaalrun voor omzet zonder boeking; zonder --uitvoeren alleen de proefstand"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, required=True, help="Slug van de bakkerij")
        parser.add_argument("--vanaf", type=str, required=True, help="Eerste dag (JJJJ-MM-DD)")
        parser.add_argument("--tot", type=str, required=True, help="Laatste dag (JJJJ-MM-DD)")
        parser.add_argument("--contant", type=str, help="Bestelnummers die contant betaald zijn")
        parser.add_argument("--geen-omzet", type=str, help="Bestelnummers zonder omzet")
        parser.add_argument("--reden", type=str, help="Naam van de reden bij --geen-omzet")
        parser.add_argument("--toelichting", type=str, default="", help="Uitleg bij --geen-omzet")
        parser.add_argument("--uitvoeren", action="store_true", help="Voer de lijst uit")

    def handle(self, *args: Any, **options: Any) -> None:
        tenant = Tenant.objects.filter(slug=options["tenant"]).first()
        if tenant is None:
            raise CommandError("Onbekende bakkerij")
        since, until = self._date(options["vanaf"]), self._date(options["tot"])
        # Gisteren en vandaag zijn nog van de nachtrun; de inhaalrun blijft daarvan af.
        if until > timezone.localdate() - timedelta(days=2):
            raise CommandError("--tot mag hooguit eergisteren zijn")
        no_revenue = _numbers(options.get("geen_omzet"))
        reason = self._reason(tenant, options.get("reden")) if no_revenue else None

        plan = build_plan(
            tenant,
            since,
            until,
            cash_numbers=_numbers(options.get("contant")),
            no_revenue_numbers=no_revenue,
        )
        self._print(plan)
        if plan.refused and options["uitvoeren"]:
            raise CommandError("Niet uitgevoerd: los eerst de geweigerde regels op.")
        if not options["uitvoeren"]:
            self.stdout.write("Proefstand: er is niets gewijzigd.")
            return
        result = execute(tenant, plan, reason=reason, note=options["toelichting"][:255])
        self.stdout.write(f"Uitgevoerd: {result}")

    def _print(self, plan: CatchupPlan) -> None:
        w = self.stdout.write
        for order in plan.cash:
            w(f"contant: {order.order_number} {order.total}")
        for order in plan.no_revenue:
            w(f"geen omzet: {order.order_number} {order.total}")
        for day, orders in plan.days.items():
            total = sum(o.total for o in orders)
            w(f"dagomzet {day}: {len(orders)} bestelling(en), {total}")
            for order in orders:
                w(f"  {order.order_number} {order.total} ({order.payment_method or 'leeg'})")
        for invoice in plan.invoices:
            w(f"factuur klaarzetten: {invoice.invoice_number} {invoice.total_incl_vat}")
        for line in plan.refused:
            w(f"GEWEIGERD {line}")
        if plan.is_empty() and not plan.refused:
            w("Niets te doen.")

    @staticmethod
    def _date(value: str) -> date:
        try:
            return date.fromisoformat(value)
        except ValueError as e:
            raise CommandError("Datum verwacht als JJJJ-MM-DD") from e

    @staticmethod
    def _reason(tenant: Tenant, name: str | None) -> Any:
        from orders.services.order_settlement import reasons_for

        reason = reasons_for(tenant).filter(name__iexact=name or "").first()
        if reason is None:
            raise CommandError("--geen-omzet vraagt --reden met een bestaande, actieve reden")
        return reason
