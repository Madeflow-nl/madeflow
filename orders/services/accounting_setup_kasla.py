"""Inrichting per kasla (PLAN_KASLADES COMMIT_5): welke kas of rekening hoort bij welke la.

Alleen voor lades die niet de standaardla zijn. Een la zonder keuze telt in de boekhouding als de
standaardla; een keuze is dus nooit verplicht. Het formulier levert ``{"kasla": {la: waarde},
"kasla_tussen": rekening}``; elk pakket bewaart dat onder zijn eigen sleutel.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.services.accounting_setup_facts import SetupFacts

FORM_KEY = "kasla"
TRANSIT_FORM_KEY = "kasla_tussen"


def lades_voor_inrichting(tenant: Tenant) -> tuple[tuple[str, str], ...]:
    """De actieve lades behalve de standaardla, als ``(id, naam)``."""
    from kassa.models import Kaslade

    return tuple(
        (str(la.pk), la.naam)
        for la in Kaslade.objects.filter(tenant=tenant, actief=True, standaard=False).order_by(
            "naam", "pk"
        )
    )


def gekozen(waarden: dict[str, Any] | None, facts: SetupFacts) -> dict[str, str]:
    """De keuzes voor lades die er nu zijn; lege keuzes vallen weg."""
    bekend = {la for la, _naam in facts.lades}
    return {str(la): str(v) for la, v in (waarden or {}).items() if v and str(la) in bekend}


def rows(opgeslagen: dict[str, Any] | None, facts: SetupFacts) -> list[dict[str, str]]:
    """Eén rij per la voor de inrichtkaart."""
    waarden = opgeslagen or {}
    return [
        {"la": la, "naam": naam, "value": str(waarden.get(la) or "")} for la, naam in facts.lades
    ]
