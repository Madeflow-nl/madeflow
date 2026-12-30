"""Context processors voor accounts-app.

`customer_account` maakt het CustomerAccount van de ingelogde shop-klant
beschikbaar in alle webshop-templates. Gebruikt voor conditional UI-elementen
zoals de "Mijn herhalingen" menu-link die alleen verschijnt voor klanten met
rekeningbestel.
"""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest

from accounts.utils import get_customer_account


def customer_account(request: HttpRequest) -> dict[str, Any]:
    """Voeg `customer_account` toe aan de template-context.

    Returns dict met `customer_account` = CustomerAccount of None.
    Geen DB-call als de gebruiker niet is geauthenticeerd.
    """
    if not getattr(request, "user", None) or not request.user.is_authenticated:
        return {"customer_account": None}
    return {"customer_account": get_customer_account(request)}
