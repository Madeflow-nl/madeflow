"""
Transitie-diagnose-tool. Vergelijkt classic- en flow-mode tijdens de
herschrijving van de PDF-renderer. Wordt verwijderd in COMMIT_5 van
PLAN_PDF_PANEL_DOORLOOP. Zoekt order zonder strikte `for_tenant`-scope voor
dev-gemak; `--tenant` forceert expliciete scope. Niet bedoeld voor productie.
"""

from __future__ import annotations

from argparse import ArgumentParser
from decimal import Decimal
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand

from core.models import Tenant
from orders.models import Order
from orders.packing_slip_context import build_packing_slip_context
from orders.pdf.dispatcher import generate_packing_slip_pdf
from orders.utils import get_pakbon_number


class Command(BaseCommand):
    help = (
        "Genereer een classic-mode pakbon-PDF voor side-by-side vergelijking met flow-mode. "
        "Flow-mode is beschikbaar vanaf COMMIT_2. Transitie-tool, verwijderd in COMMIT_5."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--order-id",
            type=int,
            required=True,
            help="Order-ID (integer, primary key).",
        )
        parser.add_argument(
            "--tenant",
            default=None,
            help="Tenant-slug. Optioneel; forceert scope wanneer meerdere tenants hetzelfde "
            "order-ID gebruiken.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        order_id: int = options["order_id"]
        tenant_slug: str | None = options["tenant"]

        order = self._find_order(order_id, tenant_slug)

        context = _build_pakbon_context(order)

        classic_bytes = generate_packing_slip_pdf(context, layout="classic", paper_size="A5")
        classic_path = Path(f"/tmp/compare_order_{order_id}_classic.pdf")  # noqa: S108
        classic_path.write_bytes(classic_bytes)
        self.stdout.write(f"classic: {classic_path} ({len(classic_bytes)} bytes)")

        flow_bytes = generate_packing_slip_pdf(context, layout="flow", paper_size="A5")
        flow_path = Path(f"/tmp/compare_order_{order_id}_flow.pdf")  # noqa: S108
        flow_path.write_bytes(flow_bytes)
        self.stdout.write(f"flow:    {flow_path} ({len(flow_bytes)} bytes)")

    def _find_order(self, order_id: int, tenant_slug: str | None) -> Order:
        if tenant_slug is not None:
            try:
                tenant = Tenant.objects.get(slug=tenant_slug)
            except Tenant.DoesNotExist as exc:
                raise SystemExit(f"Tenant '{tenant_slug}' niet gevonden.") from exc
            qs = Order.objects.for_tenant(tenant).filter(id=order_id)
        else:
            qs = Order.objects.filter(id=order_id)

        matches: list[Order] = list(qs)
        if not matches:
            raise SystemExit("Order niet gevonden.")
        if len(matches) > 1:
            raise SystemExit("Meerdere tenants hebben deze order, geef --tenant op.")
        return matches[0]


def _build_pakbon_context(order: Order) -> dict[str, Any]:
    """Bouw pakbon-context uit een Order.

    Spiegelt de logica van ``orders.views.pdf_views.packing_slip`` (regels 77-117
    op moment van schrijven). Bewust gedupliceerd: de view blijft ongewijzigd en
    deze command wordt in COMMIT_5 verwijderd, dus een gedeelde helper zou direct
    weer verdwijnen.
    """
    order_lines = list(order.lines.select_related("product").all())

    total_quantity = 0
    total_amount_incl_vat = Decimal("0.00")
    for line in order_lines:
        qty = line.quantity or 0
        total_quantity += qty
        line_total_excl = line.total_price or Decimal("0.00")
        line_tax = line.total_tax or Decimal("0.00")
        total_amount_incl_vat += line_total_excl + line_tax

    return build_packing_slip_context(
        order=order,
        order_lines=order_lines,
        pakbon_number=get_pakbon_number(order),
        pickup_date=order.fulfilment_date,
        notes=order.notes or "",
        total_quantity=total_quantity,
        total_amount=total_amount_incl_vat,
    )
