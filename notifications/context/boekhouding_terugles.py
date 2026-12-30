"""Melding aan de bakker: wat het teruglezen uit het boekhoudpakket vannacht nieuw vond.

Keuze eigenaar 26 nov 2026: Exact is leidend en de administratie is van de klant; de klant krijgt
het zelf te horen, per mail aan het meldadres van de bakkerij. Context uit de wachtrij: alleen
datums, aantallen, de naam van het pakket en de inrichtzinnen, geen klantgegevens.
"""

from __future__ import annotations

from datetime import date
from typing import Any


def build_boekhouding_terugles_context(context_ids: dict[str, Any], link: str) -> dict[str, Any]:
    """Context voor `templates/emails/boekhouding_terugles_bakker.html`; ``link`` is absoluut."""
    from orders.services.accounting_readback_notice import day_label, days_label

    label = str(context_ids.get("provider") or "je boekhoudpakket")
    gone = [date.fromisoformat(d) for d in context_ids.get("gone") or []]
    changed = [date.fromisoformat(d) for d in context_ids.get("changed") or []]
    oldest = context_ids.get("oldest_open")
    return {
        "subject": f"{label}: er is iets veranderd aan boekingen van MadeFlow",
        "pakket": label,
        "verwijderd": days_label(gone) if gone else "",
        "gewijzigd": days_label(changed) if changed else "",
        "te_verwerken": int(context_ids.get("open_count") or 0),
        "oudste": day_label(date.fromisoformat(oldest)) if oldest else "",
        "inrichting": " ".join(str(s) for s in context_ids.get("setup_missing") or []),
        "link": link,
    }
