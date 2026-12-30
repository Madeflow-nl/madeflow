"""Datum- en bedragnotatie op factuur-PDF's in de documenttaal (65T001).

De renderer draait binnen `documenttaal(invoice)` (COMMIT_65), dus de actieve taal is de
taal van de factuur. Nederlands blijft exact zoals het was ("€ 1234,50", "€ -5,00",
"15/03/2026", "24 november 2026"); EN/DE/FR volgen de gewone notatie van die taal
(besluit 46C002). Alleen weergave: rekenwaarden en snapshots blijven ongemoeid.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from xml.sax.saxutils import escape

from django.utils import dateformat
from django.utils.translation import get_language

from core.templatetags.core_tags import bedrag

_KORTE_DATUM = {"de": "%d.%m.%Y"}
_LANGE_DATUM = {"de": "j. F Y"}


def _taal() -> str:
    return (get_language() or "nl")[:2]


def pdf_bedrag(amount_str: str) -> str:
    """Bedragstring uit de snapshot ('21.00') in de documenttaal."""
    val = Decimal(amount_str)
    if _taal() == "nl":
        return f"€ {val:.2f}".replace(".", ",")
    return bedrag(val)


def pdf_datum(waarde: date | datetime) -> str:
    """Korte datum: NL/EN/FR '15/03/2026', DE '15.03.2026'."""
    return waarde.strftime(_KORTE_DATUM.get(_taal(), "%d/%m/%Y"))


def pdf_iso_datum(date_str: str) -> str:
    """ISO-datumstring ('2026-03-15') als korte datum; onleesbaar blijft zoals het is."""
    try:
        return pdf_datum(date.fromisoformat(date_str))
    except (TypeError, ValueError):
        return date_str


def pdf_lange_datum(waarde: date) -> str:
    """Datum met maandnaam: NL '24 november 2026', DE '24. November 2026'."""
    return dateformat.format(waarde, _LANGE_DATUM.get(_taal(), "j F Y"))


def spatieer(tekst: str) -> str:
    """Kopje in gespatieerde hoofdletters voor ReportLab: 'Product' -> 'P&nbsp;R&nbsp;...'."""
    return "&nbsp;".join(escape(teken) for teken in tekst.upper())
