"""Betaalvalidatie op een reeds opgeloste prijs- en afhaalcontext."""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext

from accounts.models import CustomerAccount
from core.logging import get_logger
from core.models import Tenant
from orders.models import PickupLocation
from pricing.services import get_effective_payment_methods
from products.models import PriceCategory

logger = get_logger(__name__)


def _niet_beschikbaar(methode: str) -> str:
    """ "Betaalwijze 'cod' is niet beschikbaar." in de taal van de aanvraag (49T047)."""
    return gettext("Betaalwijze '%(methode)s' is niet beschikbaar.") % {"methode": methode}


def validate_checkout_payment(
    *,
    tenant: Tenant,
    account: CustomerAccount | None,
    payment_method: str,
    price_category: PriceCategory | None,
    pickup_location: PickupLocation | None,
) -> int | None:
    """Zelfde fail-closed controles als de gewone checkout, zonder nieuwe queries."""
    from orders.services.webshop_checkout import CheckoutValidationError

    # Betaalwijze tegen de effective-cascade (fail-closed vangnet, ADR-0002 R2).
    if price_category:
        effective_methods = get_effective_payment_methods(
            tenant,
            price_category,
            customer_account=account,
            pickup_location=pickup_location,
        )
    else:
        effective_methods = ["mollie"]

    if payment_method not in effective_methods:
        logger.warning(
            "payment_method_rejected",
            method=payment_method,
            effective=effective_methods,
            location_id=pickup_location.pk if pickup_location else None,
        )
        # Foutteksten in de taal van de aanvraag (49T047); NL woordelijk gelijk.
        raise CheckoutValidationError(_niet_beschikbaar(payment_method), 400)

    # on_account vereist een actief account met permissie.
    payment_term_days: int | None = None
    if payment_method == "on_account":
        if not account or not account.is_active or not account.allows_on_account:
            raise CheckoutValidationError(
                gettext("Je hebt geen toestemming om op rekening te bestellen."), 403
            )
        payment_term_days = account.payment_term_days

    # Buitendeur: Mollie vereist een eigen tenant-key (fail-closed, geen globale
    # fallback). Weiger vóór order-creatie, anders ontstaat een wees-order.
    # Demo-tenants slaan Mollie verderop over en hoeven geen key.
    if payment_method == "mollie" and not tenant.is_demo and not tenant.mollie_api_key:
        logger.warning("mollie_key_missing", tenant=getattr(tenant, "slug", None))
        raise CheckoutValidationError(
            gettext("Online betalen is voor deze winkel nog niet ingesteld."), 400
        )

    return payment_term_days


def block_cod_bij_bezorgen(data: dict[str, Any]) -> None:
    """Betalen bij afhalen kan alleen bij afhalen (besluit 17 nov 2026).

    Bij bezorgen of post is er geen moment om te innen; de order ging anders zonder
    betaling in productie. De webshop toont de keuze daar ook niet meer.
    """
    from orders.services.webshop_checkout import CheckoutValidationError

    if data.get("payment_method") == "cod" and data["fulfilment_type"] == "delivery":
        raise CheckoutValidationError(_niet_beschikbaar("cod"), 400)
