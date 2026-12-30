"""Helper voor de "online betalen of bij ophalen?" beslissing per wijziging.

Sinds COMMIT_12. Wordt later (COMMIT_13) gebruikt door de Mollie-bijbetaal-
service en kan in een toekomstig commit ook in de checkout-flow.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.models import Tenant


def requires_online_payment(amount: Decimal, tenant: Tenant) -> bool:
    """Return True als `amount` >= de tenant-grens voor online betalen.

    Gebruikt `tenant.payment_settings.min_online_payment_amount` (default 5.00,
    auto-aangemaakt door de post_save signal in `payments/signals.py`).
    """
    settings = tenant.payment_settings
    return amount >= settings.min_online_payment_amount
