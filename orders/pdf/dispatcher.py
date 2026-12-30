"""Tijdelijke dispatcher tussen classic- en flow-PDF-renderers.

Default is flow sinds 2026-04-16 (COMMIT_4). Classic beschikbaar via
layout="classic" voor rollback-noodgevallen. In COMMIT_5 verdwijnt deze
file: callers importeren dan weer direct uit de hernoemde renderers.
"""

from __future__ import annotations

from typing import Any, Literal

from orders.pdf.invoice_reportlab import generate_invoice_pdf_classic
from orders.pdf.invoice_reportlab_v2 import generate_invoice_pdf_flow
from orders.pdf.packing_slip_reportlab import generate_packing_slip_pdf_classic
from orders.pdf.packing_slip_reportlab_v2 import generate_packing_slip_pdf_flow

Layout = Literal["classic", "flow"]


def generate_invoice_pdf(context: dict[str, Any], layout: Layout = "flow") -> bytes:
    """Dispatch factuur-PDF naar classic- of flow-renderer.

    Args:
        context: InvoiceContext dict.
        layout: "flow" (default) of "classic" (rollback).
    """
    if layout == "flow":
        return generate_invoice_pdf_flow(context)
    if layout == "classic":
        return generate_invoice_pdf_classic(context)
    raise ValueError(f"Onbekende layout: {layout!r}. Gebruik 'classic' of 'flow'.")


def generate_packing_slip_pdf(
    context: dict[str, Any],
    layout: Layout = "flow",
    paper_size: str = "A5",
) -> bytes:
    """Dispatch pakbon-PDF naar classic- of flow-renderer.

    Args:
        context: PackingSlipContext dict (van `build_packing_slip_context`).
        layout: "flow" (default) of "classic" (rollback).
        paper_size: "A5" (default) of "A4".
    """
    if layout == "flow":
        return generate_packing_slip_pdf_flow(context, paper_size=paper_size)
    if layout == "classic":
        return generate_packing_slip_pdf_classic(context, paper_size=paper_size)
    raise ValueError(f"Onbekende layout: {layout!r}. Gebruik 'classic' of 'flow'.")
