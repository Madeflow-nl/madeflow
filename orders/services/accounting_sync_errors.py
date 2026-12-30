"""Lees en vertaal de reden van een mislukte boekhoud-sync voor de bakker.

Read-side helper: de reden bestaat al in `AccountingSyncLog.error_message`
(geschreven door `accounting_sync.py`), maar werd nergens getoond. Hier halen we
de meest recente logregel op en vertalen de rauwe (vaak technische) fouttekst
naar een nette NL-zin. Onbekende patronen vallen terug op de rauwe tekst, zodat
de bakker nooit een lege regel of een crash ziet.

Bewust GEEN nieuw model-veld: de log is de single source of truth (geen migratie).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from orders.models import Invoice

# Whitelist: (substring in rauwe fouttekst, nette NL-zin). Eerste match wint.
_KNOWN_PATTERNS: list[tuple[str, str]] = [
    (
        "limit_reached",
        "Moneybird: het maximum aantal facturen voor je abonnement is bereikt. "
        "Upgrade je Moneybird-abonnement of verwijder oude concepten en probeer opnieuw.",
    ),
    (
        "rate limit",
        "Moneybird gaf tijdelijk te veel verzoeken aan (rate limit). "
        "De sync probeert het later vanzelf opnieuw.",
    ),
    (
        "Geen email",
        "Deze factuur heeft geen e-mailadres bij de klant. Vul een e-mailadres in "
        "bij de klantgegevens en synchroniseer opnieuw.",
    ),
]


def humanize_sync_error(error_message: str) -> str:
    """Vertaal een rauwe sync-fouttekst naar een nette NL-zin.

    Een bekend patroon levert een vaste zin; een onbekende tekst wordt
    ongewijzigd teruggegeven (rauwe fallback, nooit leeg bij niet-lege input).
    """
    for needle, friendly in _KNOWN_PATTERNS:
        if needle in error_message:
            return friendly
    return error_message


def get_latest_sync_error(invoice: Invoice) -> str | None:
    """Geef de (vertaalde) reden van de meest recente sync-poging, of None.

    None als er geen logregel is of de laatste regel geen `error_message` bevat.
    De query loopt via `invoice.sync_logs` en is daardoor tenant-veilig.
    """
    log = invoice.sync_logs.order_by("-timestamp").first()
    if log is None or not log.error_message:
        return None
    return humanize_sync_error(log.error_message)
