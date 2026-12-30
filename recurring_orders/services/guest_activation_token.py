"""Token van de activatielink voor een vaste bestelling als gast (besluit B5).

Eigen scope en salt, met tenant, intentie en stempel. Niet de token van
``herhaling/bevestigen/`` hergebruiken: die laadt alleen ``pending`` machtigingen,
start een nieuwe betaling en deelt zijn TTL met de bakkersflow. De activatie zelf
staat in ``recurring_orders/services/guest_activation.py``.

Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from django.core import signing
from django.utils import timezone

from recurring_orders.models import (
    INTENT_STATUS_ACTIVATED,
    INTENT_STATUS_AWAITING_ACTIVATION,
    RecurringCheckoutIntent,
)

if TYPE_CHECKING:
    from core.models import Tenant

ACTIVATION_SALT = "recurring-guest-activation"
ACTIVATION_SCOPE = "vaste-bestelling-activeren"
#: Ruimer dan de termijn van 72 uur; de echte grens is ``activation_expires_at`` plus
#: de stempel uit de database. Deze max_age vangt alleen oeroude tokens af.
ACTIVATION_TOKEN_MAX_AGE = int(timedelta(days=4).total_seconds())

LINK_OPEN = "open"
LINK_ACTIVATED = "activated"
LINK_EXPIRED = "expired"


@dataclass(frozen=True)
class ActivationLink:
    """Wat een geldig ondertekend token oplevert: de intentie en haar stand."""

    intent: RecurringCheckoutIntent
    state: str


def make_activation_token(intent: RecurringCheckoutIntent) -> str:
    """Ondertekend token voor de activatielink van deze intentie (scope + salt)."""
    return signing.dumps(
        {
            "scope": ACTIVATION_SCOPE,
            "tenant": intent.tenant_id,
            "intent": intent.pk,
            "stamp": intent.activation_stamp,
        },
        salt=ACTIVATION_SALT,
    )


def load_activation_link(token: str, tenant: Tenant) -> ActivationLink | None:
    """Laad de intentie achter een activatietoken, fail-closed.

    Waarheids-contract: ``None`` bij een ongeldige handtekening, een oeroud token,
    een verkeerde scope, een andere tenant, een onbekende intentie, of een intentie
    zonder activatieplicht. Een al geactiveerde intentie geeft ``activated`` (tweede
    klik). Een wachtende intentie met een oude stempel of voorbij haar termijn, of een
    vervallen intentie, geeft ``expired``. Muteert niets.
    """
    try:
        data: dict[str, Any] = signing.loads(
            token, max_age=ACTIVATION_TOKEN_MAX_AGE, salt=ACTIVATION_SALT
        )
    except (signing.BadSignature, signing.SignatureExpired):
        return None
    if data.get("scope") != ACTIVATION_SCOPE or data.get("tenant") != tenant.pk:
        return None
    intent_id = data.get("intent")
    if not isinstance(intent_id, int):
        return None
    intent: RecurringCheckoutIntent | None = (
        RecurringCheckoutIntent.objects.for_tenant(tenant)
        .select_related("customer", "source_order", "activated_schedule", "tenant")
        .filter(pk=intent_id, requires_activation=True)
        .first()
    )
    if intent is None:
        return None
    if intent.status == INTENT_STATUS_ACTIVATED:
        return ActivationLink(intent, LINK_ACTIVATED)
    if intent.status == INTENT_STATUS_AWAITING_ACTIVATION and _is_open(intent, data.get("stamp")):
        return ActivationLink(intent, LINK_OPEN)
    return ActivationLink(intent, LINK_EXPIRED)


def _is_open(intent: RecurringCheckoutIntent, stamp: object) -> bool:
    return bool(
        intent.activation_stamp
        and stamp == intent.activation_stamp
        and intent.activation_expires_at is not None
        and timezone.now() < intent.activation_expires_at
    )
