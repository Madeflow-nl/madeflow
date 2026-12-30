"""
Transitie-diagnose-tool. Vergelijkt classic- en flow-mode tijdens de
herschrijving van de PDF-renderer. Wordt verwijderd in COMMIT_5 van
PLAN_PDF_PANEL_DOORLOOP. Zoekt factuur zonder strikte `for_tenant`-scope voor
dev-gemak; `--tenant` forceert expliciete scope. Niet bedoeld voor productie.
"""

from __future__ import annotations

from argparse import ArgumentParser
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand

from core.models import Tenant
from orders.invoice_context import build_invoice_context
from orders.models import Invoice
from orders.pdf.dispatcher import generate_invoice_pdf


class Command(BaseCommand):
    help = (
        "Genereer een classic-mode factuur-PDF voor side-by-side vergelijking met flow-mode. "
        "Flow-mode is beschikbaar vanaf COMMIT_2. Transitie-tool, verwijderd in COMMIT_5."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--invoice-number",
            required=True,
            help="Factuurnummer, bijv. KRS-2026-0011.",
        )
        parser.add_argument(
            "--tenant",
            default=None,
            help="Tenant-slug. Optioneel; forceert scope wanneer meerdere tenants hetzelfde "
            "factuurnummer gebruiken.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        invoice_number: str = options["invoice_number"]
        tenant_slug: str | None = options["tenant"]

        invoice = self._find_invoice(invoice_number, tenant_slug)

        context = build_invoice_context(invoice)

        classic_bytes = generate_invoice_pdf(context, layout="classic")
        classic_path = Path(f"/tmp/compare_{invoice_number}_classic.pdf")  # noqa: S108
        classic_path.write_bytes(classic_bytes)
        self.stdout.write(f"classic: {classic_path} ({len(classic_bytes)} bytes)")

        flow_bytes = generate_invoice_pdf(context, layout="flow")
        flow_path = Path(f"/tmp/compare_{invoice_number}_flow.pdf")  # noqa: S108
        flow_path.write_bytes(flow_bytes)
        self.stdout.write(f"flow:    {flow_path} ({len(flow_bytes)} bytes)")

    def _find_invoice(self, invoice_number: str, tenant_slug: str | None) -> Invoice:
        if tenant_slug is not None:
            try:
                tenant = Tenant.objects.get(slug=tenant_slug)
            except Tenant.DoesNotExist as exc:
                raise SystemExit(f"Tenant '{tenant_slug}' niet gevonden.") from exc
            qs = Invoice.objects.for_tenant(tenant).filter(invoice_number=invoice_number)
        else:
            qs = Invoice.objects.filter(invoice_number=invoice_number)

        matches: list[Invoice] = list(qs)
        if not matches:
            raise SystemExit("Factuur niet gevonden.")
        if len(matches) > 1:
            raise SystemExit("Meerdere tenants hebben deze factuur, geef --tenant op.")
        return matches[0]
