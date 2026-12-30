"""Regels voor een vaste bestelling vanuit de checkout zonder ingelogd account.

Een gast (of een klant die niet is ingelogd) mag in de checkout "Vaste bestelling"
kiezen, maar alleen met automatische incasso, aangevinkte toestemming, een
iDEAL-betaling via Mollie en een bedrag boven nul: de eerste betaling legt de
machtiging vast en de klik in de mail activeert. De serializer gebruikt dezelfde
teksten aan de buitendeur; ``orders/services/webshop_checkout.py`` roept deze
functies als fail-closed vangnet aan.

Geen enkele reden hier gaat over het e-mailadres of een bestaand klantrecord: de
respons mag niet verraden of een adres al bekend is.

Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.utils.translation import gettext, gettext_noop

from recurring_orders.services.consent import DIRECT_DEBIT_CONSENT_REQUIRED
from recurring_orders.services.mandate import (
    PAYMENT_METHOD_DIRECT_DEBIT,
    direct_debit_tenant_refusal_reason,
)

# NL-bron (gettext_noop); de weigerfuncties geven de tekst in de taal van het verzoek (49T032).
GUEST_NEEDS_DIRECT_DEBIT = gettext_noop(
    "Een vaste bestelling zonder account kan alleen met automatische incasso."
)
GUEST_NEEDS_IDEAL = gettext_noop(
    "Een vaste bestelling met automatische incasso begint met een betaling via iDEAL."
)
GUEST_NOT_AVAILABLE = gettext_noop(
    "Een vaste bestelling met automatische incasso kan nu niet bij deze bakkerij."
)
ZERO_TOTAL = gettext_noop("Een vaste bestelling met incasso kan niet bij een bestelling van € 0.")

#: De betaalwijze op de order die een iDEAL-eerste-betaling kan starten.
ORDER_PAYMENT_MOLLIE = "mollie"

RECURRING_NO_COD_OR_BITCOIN = gettext_noop(
    "Een vaste bestelling met automatische incasso kun je niet betalen bij het afhalen of met bitcoin."
)
#: Betaalwijzen op de order die nooit een vaste bestelling met incasso starten (13 sep 2026).
_ORDER_PAYMENTS_NOT_DIRECT_DEBIT = frozenset({"cod", "bitcoin"})


def recurring_payment_refusal(
    order_payment_method: str, recurring_payment_method: str
) -> str | None:
    """Mag deze order met deze betaalwijze een vaste bestelling starten?

    Waarheids-contract: ``None`` behalve bij een vaste bestelling met incasso die bij
    het afhalen of met bitcoin wordt afgerekend; dan de vaste tekst. Op rekening mag
    elke betaalwijze: die klant krijgt toch een factuur en bevestigt niets. Een gast
    valt al eerder onder ``guest_recurring_refusal`` (alleen iDEAL). Muteert niets.
    """
    if (
        recurring_payment_method == PAYMENT_METHOD_DIRECT_DEBIT
        and order_payment_method in _ORDER_PAYMENTS_NOT_DIRECT_DEBIT
    ):
        return gettext(RECURRING_NO_COD_OR_BITCOIN)
    return None


def guest_recurring_refusal(
    *,
    tenant: Any,
    recurring_intent: dict[str, Any],
    order_payment_method: str,
) -> str | None:
    """Waarom mag deze gast deze herhaalwens niet opgeven?

    Waarheids-contract (fail-closed): ``None`` alleen bij incasso, een echte
    ``True`` als toestemming, betaalwijze Mollie op de order en een open
    bakkerijpoort. Elke andere uitkomst is een vaste, klantvriendelijke tekst.
    Vraagt nooit iets over de klant of het e-mailadres. Muteert niets.
    """
    if recurring_intent.get("payment_method", "") != PAYMENT_METHOD_DIRECT_DEBIT:
        return gettext(GUEST_NEEDS_DIRECT_DEBIT)
    if recurring_intent.get("direct_debit_consent") is not True:
        return gettext(DIRECT_DEBIT_CONSENT_REQUIRED)
    if order_payment_method != ORDER_PAYMENT_MOLLIE:
        return gettext(GUEST_NEEDS_IDEAL)
    if direct_debit_tenant_refusal_reason(tenant) is not None:
        return gettext(GUEST_NOT_AVAILABLE)
    return None


def recurring_total_refusal(total: Decimal | None) -> str | None:
    """Een eerste incassobetaling vraagt een bedrag boven nul; anders de vaste tekst."""
    if total is None or total <= 0:
        return gettext(ZERO_TOTAL)
    return None
