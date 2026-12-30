"""Betaalwijzes per klantgroep opslaan (PLAN_BACKOFFICE_OPRUIMEN COMMIT_16b).

Vroeger synchroniseerde het opslaan van de tab Bestelproces deze vinkjes mee; de kaart
staat nu op de tab Betalingen en heeft een eigen opslagroute, zodat opslaan op
Bestelproces de betaalwijzes niet meer kan overschrijven.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from products.models import PriceCategory

if TYPE_CHECKING:
    from core.models import Tenant

#: Volgorde waarin de keuzes worden opgeslagen.
BETAALWIJZES = ("mollie", "cod", "on_account", "bitcoin")


def sla_betaalwijzes_op(tenant: Tenant, keuzes: Mapping[int, set[str]]) -> int:
    """Zet per klantgroep van ``tenant`` de aangevinkte betaalwijzes; geeft het aantal wijzigingen.

    Fail-closed: groepen van een andere bakkerij worden genegeerd; "bitcoin" alleen met de
    feature gate ``bitcoin_enabled``; een groep zonder keuze valt terug op online betalen.
    """
    gewijzigd = 0
    for cat in PriceCategory.objects.for_tenant(tenant):
        aan = keuzes.get(cat.pk, set())
        methods = [
            code
            for code in BETAALWIJZES
            if code in aan and (code != "bitcoin" or tenant.bitcoin_enabled)
        ] or ["mollie"]
        if cat.allowed_payment_methods != methods:
            cat.allowed_payment_methods = methods
            cat.save(update_fields=["allowed_payment_methods", "updated_at"])
            gewijzigd += 1
    return gewijzigd
