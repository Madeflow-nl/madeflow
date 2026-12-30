"""Retry-identiteit per event en ontvanger (COMMIT_72, docs/features/meertaligheid.md).

Een bounce met een vastgelegde mailcontext (COMMIT_67/70) krijgt een eigen sleutel
`tenant:mail_type:ctx<id>`: de context is uniek per tenant, event en ontvanger, dus twee
ontvangers van dezelfde order en een tweede event aan dezelfde ontvanger krijgen elk hun
eigen retry-staat. De taal zit niet in de sleutel. Zonder context blijft de oude sleutel
`tenant:mail_type:subject_id`, zodat bestaande rijen herkend worden en niet verdubbelen.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.models import Tenant
    from notifications.communication_models import CommunicationContext
    from notifications.models import BounceRetry


def retry_key_for(
    tenant: Tenant,
    mail_type: str,
    subject_id: int,
    context: CommunicationContext | None,
) -> str:
    """Ledgersleutel van één logische mail; met context per event en ontvanger."""
    if context is None:
        return f"{tenant.pk}:{mail_type}:{subject_id}"
    if context.tenant_id != tenant.pk:
        raise ValueError("bounce_identity: context hoort bij een andere tenant")
    return f"{tenant.pk}:{mail_type}:ctx{context.pk}"


def send_key_for(row: BounceRetry, subject_id: int) -> str:
    """Idempotency-key van één retrypoging; met context eigen per event en ontvanger."""
    if row.communication_context_id is None:
        return f"{row.mail_type}:{subject_id}:retry{row.attempts}"
    return f"{row.mail_type}:ctx{row.communication_context_id}:retry{row.attempts}"


def is_retry_key_for(context: CommunicationContext, mail_type: str, key: str) -> bool:
    """True als `key` een retrypoging van precies dit event is (`send_key_for`, COMMIT_73).

    Een retry draagt bewust een eigen idempotency-key per poging; de context blijft die
    van het oorspronkelijke event en ontvanger, zodat de taal meegaat.
    """
    return re.fullmatch(rf"{re.escape(mail_type)}:ctx{context.pk}:retry\d+", key) is not None
