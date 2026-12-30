"""Verklaar-actie: een drift-afwijking als "dit klopt" wegzetten.

De backoffice-actie achter de knop "Dit klopt - niet meer melden". Legt een
``ReconciliationAck`` vast met het op dat moment geboekte bedrag (bij de eindtoets: het
verschil), zodat de nachtrun de afwijking dempt zolang dat bedrag gelijk blijft (zie
``orders/services/accounting_drift.py::summarize_drift_from_findings``). Verandert het
bedrag later of verdwijnt de boeking, dan komt de melding terug.

Fail-closed vangnet (ADR-0002, twee lagen): ook als een caller de Form (`DriftAckForm`)
overslaat, weigert deze service een onbekende, sluitende of verdwenen boeking en een
boeking van een andere tenant.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError

from core.models import ReconciliationAck
from core.services.activity_log import log_activity
from orders.models import AccountingDriftFinding, DriftStatus
from orders.services.accounting_drift import ACK_SCOPE_BY_RECORD_TYPE, ack_value_for

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant


def acknowledge_drift_finding(
    tenant: Tenant,
    record_type: str,
    record_id: int,
    *,
    user: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
) -> ReconciliationAck:
    """Zet een afwijkende drift-finding als verklaard weg (fail-closed + audit).

    Weigert (``ValidationError``) als de finding niet van deze tenant bestaat, niet de
    status ``amount_mismatch`` heeft (``missing``/``ok``/``unchecked`` zijn niet
    verklaarbaar) of geen geboekt bedrag heeft. Legt ``accepted_value`` = de huidige
    ``ack_value_for`` vast en logt de actie. Idempotent: een tweede verklaring op
    hetzelfde record werkt de bestaande ack bij (geen duplicaat).
    """
    finding = (
        AccountingDriftFinding.objects.for_tenant(tenant)
        .filter(record_type=record_type, record_id=record_id)
        .first()
    )
    if finding is None:
        raise ValidationError("Deze afwijking bestaat niet (meer) voor deze bakkerij.")
    accepted_value = ack_value_for(finding)
    if finding.status != DriftStatus.AMOUNT_MISMATCH or accepted_value is None:
        raise ValidationError("Alleen een afwijkend bedrag kan als verklaard worden weggezet.")

    scope = ACK_SCOPE_BY_RECORD_TYPE.get(record_type)
    if scope is None:
        raise ValidationError("Onbekend record-type voor verklaren.")

    ack, _ = ReconciliationAck.objects.update_or_create(
        tenant=tenant,
        scope=scope,
        key=str(record_id),
        defaults={
            "accepted_value": accepted_value,
            "created_by": user if (user and user.is_authenticated) else None,
        },
    )
    log_activity(
        tenant=tenant,
        actor=user,
        action="drift_verklaard",
        target_type=record_type,
        target_id=record_id,
        target_label=finding.label,
        request=request,
    )
    return ack
