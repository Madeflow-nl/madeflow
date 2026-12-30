"""Doel-resolutie voor een ``Payment``: order of factuur.

Sinds de factuur-betaalpagina hangt een ``Payment`` aan precies een van beide.
Code die "de tenant van deze betaling" nodig heeft mag daarom niet meer blind
``payment.order.tenant`` lezen; deze module is de enige plek die de keuze maakt.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.models import Tenant
    from payments.models import Payment


def payment_tenant(payment: Payment) -> Tenant:
    """Geef de tenant van een betaling, via de order of via de factuur.

    Waarheids-contract: retourneert nooit een tenant van een ander doel dan het
    gevulde, en nooit ``None``. Fail-closed: een betaling zonder doel is door de
    ``payment_exactly_one_target``-constraint onmogelijk in de database, maar een
    los in-memory object kan het wel zijn; dat is een programmeerfout en geen
    stille "geen tenant".

    Raises:
        ValueError: als noch order noch factuur gevuld is.
    """
    order = payment.order
    if order is not None:
        return order.tenant
    invoice = payment.invoice
    if invoice is not None:
        return invoice.tenant
    raise ValueError(f"Payment {payment.pk} heeft geen order en geen factuur.")
