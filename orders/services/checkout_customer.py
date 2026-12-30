"""Bind rekeningbestellingen aan de klant van het ingelogde account."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from core.models import Tenant

REKENINGKLANT_MELDING = (
    "Bestellen op rekening kan alleen met het e-mailadres van je eigen klantaccount."
)


def rekeningklant_fout(
    *, tenant: Tenant, account: CustomerAccount | None, customer_email: str
) -> str | None:
    """Weiger een andere klant/tenant; betaalbevoegdheid heeft haar bestaande controle.

    Zonder account blijft de bestaande betaalwijzevalidatie verantwoordelijk
    voor de weigering. Deze nieuwe regel verandert die foutmeldingen niet.
    """
    if account is None:
        return None
    if (
        account.tenant_id != tenant.pk
        or account.customer.tenant_id != tenant.pk
        or account.customer.email.strip().casefold() != customer_email.strip().casefold()
    ):
        return REKENINGKLANT_MELDING
    return None
