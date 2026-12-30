"""Bonmail: de koper van een cadeaubon in de webshop krijgt de code per mail.

Aan de kassa staat de code op het scherm, op de geprinte bon en in de bonmail; daar gaat
deze mail niet uit. In de webshop is dit de enige plek waar de koper de code krijgt, dus de
mail gaat via de wachtrij (herkansen, dead-letter) en de eigenaar kan hem opnieuw sturen.
De mail zelf rendert ``notifications/email_queue/_renderers_cadeaubon.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

from django.db import transaction

from core.logging import get_logger
from core.services.activity_log import log_activity
from vouchers.services.issuance import vouchers_for_order

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

    from orders.models import Order

logger = get_logger(__name__)

MAIL_TYPE = "cadeaubon"


def _recipient(order: Order) -> str:
    return (order.customer.email or "").strip() if order.customer else ""


def _enqueue(order: Order, email: str, key: str) -> None:
    from notifications.email_queue.enqueue import enqueue

    tenant_id, order_id = order.tenant_id, order.pk

    def _send() -> None:
        from notifications.services.communication_context import context_voor_queue

        # Een mislukte wachtrij mag de bestelling nooit blokkeren; de eigenaar kan opnieuw mailen.
        try:
            # Taal van de bestelling, vast per event en ontvanger (zoals de andere ordermails).
            context = context_voor_queue(
                tenant=order.tenant,
                event_key=key,
                recipient=email,
                order=order,
                customer=order.customer,
            )
            enqueue(
                tenant_id=tenant_id,
                mail_type=MAIL_TYPE,
                recipient=email,
                context_ids={"order_id": order_id},
                idempotency_key=key,
                communication_context=context,
            )
        except Exception:
            logger.exception("cadeaubon_mail_queue_mislukt", order_id=order_id)

    transaction.on_commit(_send)


def mail_vouchers(order: Order) -> bool:
    """Zet de bonmail klaar voor een bestelling buiten de kassa; ``True`` als er een mail gaat.

    No-op voor een kassaverkoop (``fulfilment_type == "counter"``), een demo, een klant zonder
    e-mailadres of een bestelling zonder uitgegeven bonnen. Eén mail per bestelling met alle
    bonnen; de vaste sleutel maakt een herhaalde webhook onschadelijk.
    """
    # audit: geen gebruikersactie - systeemmail na de betaling; de uitgifte zelf is gelogd
    if order.tenant.is_demo or order.fulfilment_type == "counter":
        return False
    email = _recipient(order)
    bonnen = vouchers_for_order(order)
    if not email or not bonnen:
        return False
    # De sleutel volgt de laatst uitgegeven bon: komt er later een bon bij op dezelfde
    # bestelling, dan gaat er een nieuwe mail met alle codes; een herhaalde webhook niet.
    _enqueue(order, email, f"cadeaubon-{order.pk}-{max(bon.pk for bon in bonnen)}")
    return True


def resend_voucher_mail(
    order: Order, actor: AbstractBaseUser | AnonymousUser | None = None
) -> bool:
    """De eigenaar stuurt de bonmail opnieuw (mail kwijt, verkeerd adres hersteld); gelogd."""
    email = _recipient(order)
    if not email or not vouchers_for_order(order):
        return False
    _enqueue(order, email, f"cadeaubon-{order.pk}-{uuid4().hex[:12]}")
    log_activity(
        tenant=order.tenant,
        actor=actor,
        action="gift_voucher_mail_resent",
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or "",
    )
    return True
