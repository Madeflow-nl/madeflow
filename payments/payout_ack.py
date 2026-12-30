"""Verklaar-actie: een onverklaard payout-verschil als "dit klopt" wegzetten.

De backoffice-actie achter de knop "Dit klopt - niet meer melden" op het
Uitbetalingen-scherm. Mirror van de drift-kant (`orders/services/drift_ack.py`), op het
payout-spoor: legt een ``ReconciliationAck`` (scope `payout`) vast met het op dat moment
onverklaarde bedrag, zodat de telling het verschil dempt zolang het gelijk blijft (zie
`payments/payout_classify.py`). Verandert het verschil later, dan komt de melding terug.

Fail-closed vangnet (ADR-0002, twee lagen): ook als een caller de Form (`PayoutAckForm`)
overslaat, weigert deze service een onbekende payout, een payout van een andere tenant en
een verschil dat niet de status ``onverklaard`` heeft.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError

from core.models import AckScope, ReconciliationAck
from core.services.activity_log import log_activity
from payments.models import MolliePayout

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant


def acknowledge_payout(
    tenant: Tenant,
    settlement_id: str,
    *,
    user: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
) -> ReconciliationAck:
    """Zet een onverklaard payout-verschil als verklaard weg (fail-closed + audit).

    Weigert (``ValidationError``) als de payout niet van deze tenant bestaat of niet de
    status ``onverklaard`` heeft (``sluit``/``bijzonderheden``/``onderweg`` zijn niet
    verklaarbaar). Legt ``accepted_value`` = het huidige ``unexplained_amount`` vast en
    logt de actie. Idempotent: een tweede verklaring op dezelfde settlement werkt de
    bestaande ack bij (geen duplicaat).
    """
    payout = MolliePayout.objects.for_tenant(tenant).filter(settlement_id=settlement_id).first()
    if payout is None:
        raise ValidationError("Deze uitbetaling bestaat niet (meer) voor deze bakkerij.")
    if payout.reconciliation_status != MolliePayout.RECON_ONVERKLAARD:
        raise ValidationError("Alleen een onverklaard verschil kan als verklaard worden weggezet.")

    ack, _ = ReconciliationAck.objects.update_or_create(
        tenant=tenant,
        scope=AckScope.PAYOUT,
        key=settlement_id,
        defaults={
            "accepted_value": payout.unexplained_amount,
            "created_by": user if (user and user.is_authenticated) else None,
        },
    )
    log_activity(
        tenant=tenant,
        actor=user,
        action="payout_verklaard",
        target_type="payout",
        target_id=payout.pk,
        target_label=settlement_id,
        request=request,
    )
    return ack


def acked_payout_keys(tenant: Tenant) -> dict[str, Decimal]:
    """Settlement-id -> geaccepteerd bedrag voor de payout-acks van deze tenant (één query)."""
    return {
        ack.key: ack.accepted_value
        for ack in ReconciliationAck.objects.for_tenant(tenant).filter(scope=AckScope.PAYOUT)
    }


def is_payout_acked(payout: MolliePayout, acked: dict[str, Decimal]) -> bool:
    """True als dit onverklaarde payout-verschil door een ack met gelijk bedrag gedempt is.

    Alleen ``onverklaard`` telt (de andere statussen zijn geen probleem); de ack dempt
    alleen als het geaccepteerde bedrag gelijk is aan het huidige ``unexplained_amount`` -
    verandert het verschil, dan matcht de ack niet meer en meldt het weer.
    """
    if payout.reconciliation_status != MolliePayout.RECON_ONVERKLAARD:
        return False
    accepted = acked.get(payout.settlement_id)
    return accepted is not None and accepted == payout.unexplained_amount
