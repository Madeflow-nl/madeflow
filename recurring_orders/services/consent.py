"""Toestemming voor automatische incasso bij een vaste bestelling uit de checkout.

Eén bron voor de tekst die de klant aanvinkt en voor het bewijs dat we daarvan
bewaren. Template (via de checkout-context) en snapshot lezen dezelfde constanten,
zodat scherm en bewijs nooit uiteenlopen. Wijzig je de tekst, verhoog dan de
versie: oude snapshots blijven naar hun eigen versie wijzen.

Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

import copy
from datetime import datetime
from typing import Any

from django.utils import translation
from django.utils.translation import gettext, gettext_noop

from core.language_policy import normalize_language
from orders.models import Order, OrderLine
from orders.models.language_snapshot import SNAPSHOT_RECORDED

#: De toestemmingszin; de vertalingen staan in de catalogus (juridische batch 61T031, besluit
#: productowner 2026-11-18). Elke taal heeft een eigen versie: wijzig je de zin of een vertaling, verhoog
#: dan de versie van die taal. NL houdt de versie van september, zodat NL-bewijs gelijk blijft.
DIRECT_DEBIT_CONSENT_TEXT = gettext_noop(
    "Ik geef %(bakkerij)s toestemming om maandelijks automatisch af te schrijven "
    "voor mijn vaste bestelling."
)
DIRECT_DEBIT_CONSENT_VERSIONS = {
    "nl": "2026-09-13",
    "en": "2026-11-18",
    "de": "2026-11-18",
    "fr": "2026-11-18",
}
DIRECT_DEBIT_CONSENT_VERSION = DIRECT_DEBIT_CONSENT_VERSIONS["nl"]
#: Vertaald waar hij getoond wordt (`gettext`); in de checkout-JS dezelfde msgid.
DIRECT_DEBIT_CONSENT_REQUIRED = gettext_noop("Vink dit aan om je vaste bestelling te starten.")


def getoonde_taal(msgid: str) -> str:
    """De taal waarin `msgid` nu echt getoond wordt: de actieve taal, of NL zonder vertaling."""
    taal = normalize_language(translation.get_language()) or "nl"
    if taal != "nl" and gettext(msgid) == msgid:
        return "nl"
    return taal


def consent_text_for(tenant: Any) -> str:
    """De toestemmingszin zoals de klant hem leest: actieve taal, met de naam van de bakkerij."""
    return gettext(DIRECT_DEBIT_CONSENT_TEXT) % {"bakkerij": tenant.name}


def _regel(line: OrderLine) -> dict[str, Any]:
    """Aantal en getoonde naam; met vastgelegde tekst (COMMIT_50) ook taal en versies.

    Nooit de actuele productnaam van later: een regel met bewijs leest het bewijs, een
    oude regel zonder bewijs de naam zoals die bij het bestellen op de regel stond.
    """
    regel: dict[str, Any] = {"aantal": line.quantity}
    if line.text_snapshot_status == SNAPSHOT_RECORDED:
        snapshot = copy.deepcopy(line.text_snapshot)
        regel["naam"] = snapshot["product"]["text"]
        regel["getoond"] = snapshot
    else:
        regel["naam"] = line.product.name if line.product else line.line_description
    return regel


def build_consent_snapshot(
    *,
    order: Order,
    recurring_intent: dict[str, Any],
    given_at: datetime,
) -> dict[str, Any]:
    """Leg vast waar de klant toestemming voor gaf, op het moment dat hij het gaf.

    Waarheids-contract: tekst, tekstversie, taal van de tekst en van het scherm (de getoonde
    vertaling met de versie van die taal; zonder vertaling NL met de NL-versie),
    tijdstip, bedrag per keer, regels (met de vastgelegde getoonde namen, taal en
    versies) en ritme, allemaal JSON-veilig. Vastgelegd, niet herberekend: latere
    prijs-, bron- of vertaalwijzigingen raken dit bewijs niet. Muteert niets; het
    IP-adres bewaart de aanroeper apart.
    """
    # De checkout toonde de zin in de taal van de bestelling (`request.LANGUAGE_CODE`, COMMIT_60);
    # het bewijs bouwt hem in diezelfde taal na, met de versie van die taal.
    with translation.override(normalize_language(order.language) or "nl"):
        tekst = consent_text_for(order.tenant)
        tekst_taal = getoonde_taal(DIRECT_DEBIT_CONSENT_TEXT)
    return {
        "versie": DIRECT_DEBIT_CONSENT_VERSIONS[tekst_taal],
        "tekst": tekst,
        "tekst_taal": tekst_taal,
        "taal": order.language,
        "gegeven_op": given_at.isoformat(),
        "bedrag": str(order.total),
        "regels": [_regel(line) for line in order.lines.select_related("product").order_by("pk")],
        "ritme": {
            "frequentie": recurring_intent["frequency"],
            "weekdagen": sorted(recurring_intent.get("weekday_mask") or []),
            "interval_dagen": recurring_intent.get("interval_days"),
            "startdatum": str(recurring_intent["start_date"]),
        },
    }
