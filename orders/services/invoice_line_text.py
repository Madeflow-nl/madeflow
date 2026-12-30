"""Factuurregeltekst uit het bewijs op de orderregel, nooit uit het actuele product (COMMIT_63).

Een factuurregel toont wat de klant bij het bestellen zag. Een vastgelegde regel
(`recorded`) leest naam en variant uit `OrderLine.text_snapshot`; een latere productedit of
vertaling verandert de factuur dus niet. Een vrije regel (`literal`) toont haar letterlijke
omschrijving. Een oude regel zonder bewijs (`legacy_nl`) valt expliciet terug op de huidige
Nederlandse productnaam, zoals facturen dat altijd deden. Bedragen en btw raakt dit niet.
Zie docs/features/meertaligheid.md.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from orders.models.language_snapshot import SNAPSHOT_LITERAL, SNAPSHOT_RECORDED

if TYPE_CHECKING:
    from orders.models import OrderLine


@dataclass(frozen=True)
class InvoiceLineText:
    """Getoonde naam, de taal waarin hij werkelijk staat en waar hij vandaan komt."""

    name: str
    language: str | None
    status: str


def _met_variant(naam: str, variant: str) -> str:
    return f"{naam} ({variant})" if variant else naam


def invoice_line_text(line: OrderLine) -> InvoiceLineText:
    """Naam voor de factuurregel; `language` is None bij een letterlijke regel."""
    status = line.text_snapshot_status
    if status == SNAPSHOT_RECORDED:
        snapshot = line.text_snapshot
        product = snapshot["product"]
        variant = snapshot.get("variant", {}).get("text", "")
        return InvoiceLineText(_met_variant(product["text"], variant), product["language"], status)
    if status == SNAPSHOT_LITERAL or line.product is None:
        return InvoiceLineText(line.line_description or "", None, status)
    # legacy_nl: geen bewijs, dus de actuele NL-naam; nooit aangevuld of vertaald.
    naam = _met_variant(str(line.product.name), line.product.variant_name or "")
    return InvoiceLineText(naam, "nl", status)
