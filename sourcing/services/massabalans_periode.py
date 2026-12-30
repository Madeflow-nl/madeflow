"""Leesbare periode-labels voor de massabalans (gedeeld door scherm, export en archief).

Eén bron voor de periode-formattering zodat het scherm, de on-the-fly export en het
bevroren archief exact hetzelfde label tonen. De date-primitieven (``MAANDEN_NL``,
``maand_range``, ``kwartaal_range``) komen uit ``sourcing.forms``; hier zit alleen de
tekst-opmaak. Klok-vrij en read-only.
"""

from __future__ import annotations

from datetime import date

from django.utils.formats import date_format

from sourcing.forms import MAANDEN_NL, kwartaal_range, maand_range


def _maand(d: date, lokaal: bool) -> str:
    """Maandnaam: vast Nederlands (archief, export) of in de actieve taal (scherm)."""
    return date_format(d, "F") if lokaal else MAANDEN_NL[d.month]


def periode_label(start: date, end: date, *, lokaal: bool = False) -> str:
    """Korte periode-titel: 'Mei 2026', 'Q2 2026 (apr - jun)' of een datumbereik.

    ``lokaal=True`` zet de maandnamen in de actieve taal (alleen het scherm); archief en
    export houden de vaste Nederlandse namen, zodat een bevroren label nooit van taal wisselt.
    """
    if (start, end) == maand_range(start):
        return f"{_maand(start, lokaal).capitalize()} {start.year}"
    if (start, end) == kwartaal_range(start):
        kw = (start.month - 1) // 3 + 1
        return f"Q{kw} {start.year} ({_maand(start, lokaal)[:3]} - {_maand(end, lokaal)[:3]})"
    return periode_bereik(start, end, lokaal=lokaal)


def periode_bereik(start: date, end: date, *, lokaal: bool = False) -> str:
    """Het volledige datumbereik in woorden: '1 mei - 31 mei 2026'."""
    return f"{start.day} {_maand(start, lokaal)} - {end.day} {_maand(end, lokaal)} {end.year}"


def periode_titel(start: date, end: date) -> str:
    """Periode-omschrijving voor de export-kop: 'Mei 2026 (1 mei - 31 mei 2026)'."""
    return f"{periode_label(start, end)} ({periode_bereik(start, end)})"
