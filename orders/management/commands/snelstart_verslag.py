"""Verslag van de SnelStart-koppeling over een periode, om met de certificering mee te sturen.

PLAN_BOEKHOUD_SPIEGEL COMMIT_8. Alleen lezen. Markdown op stdout:
- aanroepen en fouten per dag, en het totaal met foutpercentage en limieten;
- per endpoint (methode en resource) de aanroepen en fouten, als lezen of schrijven;
- wat er geboekt is: dagomzetten (aangekomen, geweigerd, mislukt), facturen, ontvangsten;
- de eindtoets per maand (klopt of verschil).

    python manage.py snelstart_verslag --tenant snelstart-test --van 2026-12-02 --tot 2026-12-15
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser


def _pct(part: int, whole: int) -> str:
    return f"{part * 100 / whole:.1f}%" if whole else "0.0%"


class Command(BaseCommand):
    help = "Verslag van de SnelStart-koppeling over een periode (markdown)"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", required=True, help="Slug van de bakkerij")
        parser.add_argument("--van", required=True, help="Eerste dag (YYYY-MM-DD)")
        parser.add_argument("--tot", required=True, help="Laatste dag (YYYY-MM-DD)")

    def handle(self, *args: Any, **options: Any) -> None:
        from core.models import Tenant

        tenant = Tenant.objects.filter(slug=options["tenant"]).first()
        if tenant is None:
            raise CommandError(f"Geen bakkerij met slug {options['tenant']}")
        first, last = date.fromisoformat(options["van"]), date.fromisoformat(options["tot"])
        if last < first:
            raise CommandError("--tot ligt vóór --van")
        days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
        out = self.stdout.write
        out(f"# Koppeling MadeFlow en SnelStart: {first} tot en met {last}\n")
        self._calls(out, tenant.pk, days)
        self._bookings(out, tenant, first, last)
        self._month_checks(out, tenant, first, last)

    def _calls(self, out: Any, tenant_id: int, days: list[date]) -> None:
        from orders.services.providers import snelstart_calls

        total = errors = limited = 0
        per_endpoint: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        out("## Aanroepen per dag\n\n| Dag | Aanroepen | Fout | Limiet |\n|---|---:|---:|---:|")
        for day in days:
            counts = snelstart_calls.day_counts(tenant_id, day)
            total += counts["total"]
            errors += counts["errors"]
            limited += counts["rate_limited"]
            out(f"| {day} | {counts['total']} | {counts['errors']} | {counts['rate_limited']} |")
            for endpoint, ep in snelstart_calls.endpoint_counts(tenant_id, day).items():
                per_endpoint[endpoint][0] += ep["total"]
                per_endpoint[endpoint][1] += ep["errors"]
        out(
            f"\n**Totaal**: {total} aanroepen, {errors} fout ({_pct(errors, total)}), "
            f"{limited} keer een limiet.\n"
        )
        out("## Per endpoint\n\n| Endpoint | Soort | Aanroepen | Fout |\n|---|---|---:|---:|")
        for endpoint, (n, err) in sorted(per_endpoint.items(), key=lambda kv: -kv[1][0]):
            kind = "lezen" if endpoint.startswith("GET ") else "schrijven"
            out(f"| `{endpoint}` | {kind} | {n} | {err} |")
        out("")

    def _bookings(self, out: Any, tenant: Any, first: date, last: date) -> None:
        from orders.models import AccountingDelivery, Invoice, InvoiceReceipt

        deliveries = AccountingDelivery.objects.dagomzet().filter(
            tenant=tenant, provider="snelstart", created_at__date__range=(first, last)
        )
        states: dict[str, int] = defaultdict(int)
        for state in deliveries.values_list("state", flat=True):
            states[state] += 1
        arrived = deliveries.filter(state=AccountingDelivery.STATE_ARRIVED)
        twice = (
            len(list(arrived.values_list("entry_id", flat=True)))
            - arrived.values("entry_id").distinct().count()
        )
        invoices = Invoice.objects.filter(
            tenant=tenant,
            accounting_provider="snelstart",
            accounting_synced_at__date__range=(first, last),
        )
        receipts = InvoiceReceipt.objects.filter(
            tenant_id=tenant.pk, provider="snelstart", booked_at__date__range=(first, last)
        )
        out("## Geboekt\n")
        out(
            f"- Dagomzet: {states[AccountingDelivery.STATE_ARRIVED]} aangekomen, "
            f"{states[AccountingDelivery.STATE_REFUSED]} geweigerd, "
            f"{states[AccountingDelivery.STATE_FAILED]} mislukt, "
            f"{states[AccountingDelivery.STATE_UNKNOWN]} onbekend; "
            f"{twice} keer dezelfde dagomzet twee keer aangekomen."
        )
        out(
            f"- Facturen en creditnota's: {invoices.count()} als verkoopboeking, "
            f"waarvan {invoices.filter(is_credit_note=True).count()} creditnota."
        )
        out(f"- Ontvangsten op facturen: {receipts.count()} als memoriaalboeking.")
        tellingen = AccountingDelivery.objects.kastellingen().filter(
            tenant=tenant, provider="snelstart", created_at__date__range=(first, last)
        )
        out(
            f"- Kastellingen (afdracht en kasverschil): "
            f"{tellingen.filter(state=AccountingDelivery.STATE_ARRIVED).count()} aangekomen, "
            f"{tellingen.filter(state=AccountingDelivery.STATE_REFUSED).count()} geweigerd.\n"
        )

    def _month_checks(self, out: Any, tenant: Any, first: date, last: date) -> None:
        from orders.models import AccountingDriftFinding

        months = sorted({(d.year, d.month) for d in (first, last)})
        out("## Eindtoets per maand\n")
        for year, month in months:
            finding = AccountingDriftFinding.objects.filter(
                tenant=tenant, record_type="snelstart_month", record_id=year * 100 + month
            ).first()
            status = finding.status if finding else "nog niet gedraaid"
            detail = f": {finding.detail}" if finding else ""
            out(f"- {year}-{month:02d}: {status}{detail}")
