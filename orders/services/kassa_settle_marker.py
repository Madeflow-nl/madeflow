"""Single-source setter voor de ``kassa_settle_on_payment``-marker.

Achtergrond: de marker stuurt of de Mollie-webhook een aan de kassa (QR/pin)
betaalde afhaal-order direct op ``completed`` (afgehaald) zet. Hij werd op vijf
plekken los gemuteerd (``kassa/services/pickup.py``,
``orders/services/order_creation_flow.py``). In het order 2026-0748-incident wiste
een opruim-``except`` de marker stil terwijl de eerste betaling nog leefde,
waardoor de order terugviel naar ``processing`` zonder enig spoor.

Deze helper is de enige toegestane schrijver: hij zet de marker met een
expliciete ``update_fields`` (nooit een full-save die een stale kopie clobbert)
EN schrijft een structured log ``kassa_settle_marker_changed`` bij elke echte
wissel, zodat een volgend incident direct terug te lezen is. Fundament voor de
verdere fixes (idempotente tweede start, webhook-vangnet, afhaal-afbreken).
"""

from __future__ import annotations

from collections.abc import Sequence

from core.logging import get_logger
from orders.models import Order

logger = get_logger(__name__)


def set_kassa_settle_marker(
    order: Order,
    value: bool,
    *,
    via: str,
    reason: str,
    actor: object | None = None,
    extra_update_fields: Sequence[str] = (),
) -> bool:
    """Zet de ``kassa_settle_on_payment``-marker op ``order`` en log de wissel.

    Waarheids-contract:
    - Muteert UITSLUITEND het meegegeven ``order``-object; doet zelf geen query en
      geen tenant-scoping (dat is de verantwoordelijkheid van de caller, die het
      order al onder de juiste tenant/lock heeft opgehaald).
    - Schrijft altijd naar de DB met een expliciete ``update_fields`` (de marker,
      eventuele ``extra_update_fields`` die de caller op het object heeft gezet, en
      ``updated_at``), zodat een full-save met een stale kopie de marker nooit kan
      overschrijven. De save loopt ook als de waarde niet verandert, zodat de
      bestaande write-semantiek (bv. het meeschrijven van ``receipt_email`` vóór de
      betaling) behouden blijft.
    - Logt ``kassa_settle_marker_changed`` (order_number/old/new/via/reason/actor)
      ALLEEN bij een echte wissel (idempotent in de log: old == new zwijgt), en
      retourneert of de marker daadwerkelijk veranderde.

    Args:
        value: de nieuwe marker-waarde.
        via: waar de wissel vandaan komt (bv. ``kassa_pickup_pin_start``).
        reason: mensleesbare reden voor de wissel.
        actor: optionele actor (bv. de kassier); wordt als string gelogd.
        extra_update_fields: extra veldnamen die de caller al op ``order`` heeft
            gezet en in dezelfde save mee wil schrijven (bv. ``receipt_email``).
    """
    # audit: geen gebruikersactie - infra-setter; de callers loggen de gebruikersactie
    # (kassa_pickup_pin_started etc.) en deze helper schrijft een eigen structured log
    # kassa_settle_marker_changed voor de observability van de marker zelf.
    old = order.kassa_settle_on_payment
    changed = old != value
    order.kassa_settle_on_payment = value

    update_fields = ["kassa_settle_on_payment", *extra_update_fields, "updated_at"]
    order.save(update_fields=update_fields)

    if changed:
        logger.info(
            "kassa_settle_marker_changed",
            order_number=order.order_number,
            old=old,
            new=value,
            via=via,
            reason=reason,
            actor=None if actor is None else str(actor),
        )
    return changed
