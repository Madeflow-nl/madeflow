"""Welke betaalwijze een nieuwe vaste bestelling zonder machtiging krijgt (19 nov 2026).

Zie ``docs/features/vaste-bestelling-zelf-regelen.md``.
"""

from __future__ import annotations

from typing import Any

from recurring_orders.models.template import PAYMENT_METHOD_CHOICES

# De keuzes die de bakker voor een vaste bestelling ziet. Zonder "Online betaling": daar
# maakt de generator een order zonder betaallink van die blijft hangen (19 nov 2026, 1a).
BAKKER_KEUZES = [(code, label) for code, label in PAYMENT_METHOD_CHOICES if code != "mollie"]


def betaalwijze_voor_afspraak(gekozen: str, *, door_bakker: bool, tenant: Any) -> str:
    """De betaalwijze die een nieuwe afspraak zonder machtiging echt krijgt.

    Waarheids-contract (besluit productowner 19 nov 2026, 1a en 2a):
    - ``direct_debit`` gaat ongewijzigd door; die loopt via de machtiging.
    - Een klant die zelf start, krijgt altijd ``on_account``, wat de bron of zijn
      keuze ook was. Hij mag alleen starten als hij op rekening koopt of niets betaalt,
      checkout en aanmaakmail beloven hem de rekening, en alleen ``on_account`` wordt
      gefactureerd.
    - De bakker houdt een betaalwijze die de generator direct naar ``processing``
      brengt (``cod``, ``on_account``, en ``not_paid`` zolang de bakkerij betaling niet
      vooraf eist; ``orders.services.order_creation_flow._should_direct_transition``).
      Alles daarbuiten (``mollie``, ``bitcoin``, ``pin``, ``contant``) wordt
      ``on_account``.

    Waarom: de generator maakt bij een andere betaalwijze een ``pending`` order zonder
    betaallink; die valt buiten productie en overzicht en wordt na drie dagen
    geannuleerd. Aanleiding: incident 19 nov 2026.
    """
    if gekozen == "direct_debit":
        return gekozen
    if not door_bakker:
        return "on_account"
    if gekozen in ("cod", "on_account"):
        return gekozen
    if gekozen == "not_paid" and not tenant.require_payment_before_processing:
        return gekozen
    return "on_account"
