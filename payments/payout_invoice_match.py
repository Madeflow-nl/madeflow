"""Factuur-match-helper voor de payout-aansluiting (Laag 1, payout-match).

Een Mollie-payment-link voor een factuur krijgt de omschrijving
``"Factuur <invoice_number>"`` (``orders/services/invoice_email.py``). Deze pure
helper legt zo'n omschrijving terug op de bijbehorende *betaalde* ``Invoice`` van
de tenant, zodat de payout-sync (``payout_sync._match_payments``) een
factuur-betaling herkent in plaats van als 'buiten MadeFlow-periode' te tellen.

Read-only, geen Mollie, geen side-effects: los testbaar. De aansluit-rekensom
verandert hier niet - dit bepaalt alleen *of* een betaling een factuur is.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import TYPE_CHECKING

from orders.models import Invoice

if TYPE_CHECKING:
    from core.models import Tenant

# Cent-tolerantie op de bedrag-guard (afronding), consistent met
# ``payout_classify.RECON_TOLERANCE``; lokaal gehouden zodat de helper los staat.
_GUARD_TOLERANCE = Decimal("0.02")

# Exact "Factuur <nummer>": precies één token na "Factuur" (een invoice_number
# bevat nooit witruimte), niets ervoor of erna. Wijkt een echte factuur-betaling
# ooit van dit format af, dan is dat een Tripwire - niet stilletjes oprekken.
_FACTUUR_RE = re.compile(r"^\s*factuur\s+(\S+)\s*$", re.IGNORECASE)


def match_invoice_payment(
    omschrijving: str, settlement_bedrag: Decimal, tenant: Tenant
) -> Invoice | None:
    """Vind de betaalde factuur achter een settlement-betaling, of ``None``.

    Garandeert (fail-safe: bij élke twijfel ``None``):
    - geeft alleen een ``Invoice`` terug als de omschrijving exact
      ``"Factuur <invoice_number>"`` is;
    - alleen een **betaalde** factuur (``is_paid=True``) van **deze tenant**
      (``filter(tenant=...)`` - nooit cross-tenant);
    - alleen als ``settlement_bedrag`` binnen 0,02 van ``total_incl_vat`` ligt
      (bedrag-guard tegen een toevallig kloppend nummer).
    """
    match = _FACTUUR_RE.match(omschrijving or "")
    if match is None:
        return None
    # uniek per tenant (unique_invoice_number_per_tenant); None = fail-safe.
    invoice: Invoice | None = Invoice.objects.filter(
        tenant=tenant, invoice_number=match.group(1), is_paid=True
    ).first()
    if invoice is None:
        return None
    if abs(settlement_bedrag - invoice.total_incl_vat) > _GUARD_TOLERANCE:
        return None
    return invoice
