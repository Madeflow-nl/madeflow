"""Gedeelde hulp voor de taaltests van de schermen van Leveringen (BO16)."""

from __future__ import annotations

import re
from unittest import TestCase


def strak(tekst: str) -> str:
    """Haal spaties rond tags weg, zodat een test niet afhangt van de opmaak van het sjabloon."""
    return re.sub(r"\s*([<>])\s*", r"\1", tekst)


def controleer(test: TestCase, taal: str, html: str, tekst: dict[str, tuple[str, ...]]) -> None:
    """De gevraagde teksten staan er, en in een andere taal dan NL staat de NL-tekst er niet meer."""
    html = strak(html)
    for gevraagd in tekst[taal]:
        test.assertTrue(strak(gevraagd) in html, f"{taal}: {gevraagd}")
    if taal != "nl":
        for nl in tekst["nl"]:
            if nl not in tekst[taal]:
                test.assertFalse(strak(nl) in html, f"{taal} toont nog NL: {nl}")
