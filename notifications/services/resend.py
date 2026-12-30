"""Resend-service voor order-mails (Laag 2 van mail-communicatiesysteem).

Een medewerker kan via de mail-tab een bestaande order-mail opnieuw versturen.
De service is de business-rule-laag (fail-closed vangnet voor callers die de
serializer overslaan, zoals management-commands of de Django shell):

- email_type MOET in RESENDABLE_EMAIL_TYPES staan.
- Er MOET eerder een EmailDeliveryLog van dat type voor deze order bestaan
  (logbron-check; matcht de UI die de knop alleen toont op bestaande mail-rijen).
- Een cadeauorder krijgt geen reviewmail opnieuw; de bevestiging, de klaar-mail
  en de noodzakelijke mails wel (gifts.services.mail_policy).

Beide fail-closed: bij twijfel een expliciete ValueError, geen verzending.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING

from core.services.activity_log import log_activity
from notifications.email_queue.enqueue import enqueue
from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY
from notifications.models import EmailDeliveryLog
from notifications.provider_suppression import remove_from_suppression_list

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
    from django.http import HttpRequest

    from customers.models import Customer
    from orders.models import Order


# Mapping van email_type -> attribuutnaam in `notifications.services`. We
# lookup'en at call time via getattr, niet bij import: dat houdt het testbaar
# (patch op `notifications.services.send_order_confirmation` grijpt zo ook
# echt, anders blijft een eerder geimporteerde function-referentie hangen).
# Alleen types die met enkel een Order als arg verstuurbaar zijn.
_RESENDABLE_EMAIL_TYPES: dict[str, str] = {
    "order_confirmation": "send_order_confirmation",
    "payment_failed": "send_payment_failed",
    "payment_reminder": "send_payment_reminder",
    "ready_for_pickup": "send_ready_for_pickup",
    "order_shipped": "send_order_shipped",
    "review_rating": "send_review_rating",
}

RESENDABLE_EMAIL_TYPES: tuple[str, ...] = tuple(_RESENDABLE_EMAIL_TYPES.keys())

# review_rating verhuisde naar de guard-module `preferences`; de overige resendable
# types wonen nog in het services-pakket. De resend krijgt zo automatisch de
# voorkeuren-guard mee (afgemelde klant -> geen mail).
_RESENDABLE_FROM_PREFERENCES = {"review_rating"}


def _get_send_func(email_type: str) -> Callable[[Order], bool]:
    """Resolve de send-functie via getattr op de juiste module (test-vriendelijk)."""
    from notifications import services
    from notifications.services import preferences

    module = preferences if email_type in _RESENDABLE_FROM_PREFERENCES else services
    func = getattr(module, _RESENDABLE_EMAIL_TYPES[email_type])
    return func  # type: ignore[no-any-return]


class ResendNotAllowed(ValueError):
    """Resend-verzoek voldoet niet aan de business-rule (fail-closed)."""


class ReactivateNotAllowed(ValueError):
    """Reactiveer-verzoek voldoet niet aan de business-rule (fail-closed)."""


def _enqueue_resend(order: Order, email_type: str) -> bool:
    """Zet een geregistreerd type in de email-queue; True als het lukte.

    Verse uuid-key per herzending zodat `_claim_idempotency` deze bewuste resend
    nooit skipt (geen `clear_idempotency_claim` nodig: die hoort bij de hergebruikte
    dead-letter-key, C5a). Returnt False bij een ontbrekende recipient, zodat de
    caller terugvalt op de directe weg (die het lege adres zelf afhandelt).
    """
    recipient = order.customer.email if order.customer_id else ""
    if not recipient:
        return False
    enqueue(
        tenant_id=order.tenant_id,
        mail_type=email_type,
        recipient=recipient,
        context_ids={"order_id": order.id},
        idempotency_key=f"resend:{email_type}:{order.id}:{uuid.uuid4().hex}",
    )
    return True


def _log_resent(
    order: Order,
    email_type: str,
    *,
    via: str,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None,
) -> None:
    """Activity-log van een geslaagde herzending; `via` = 'queue' of 'direct'."""
    log_activity(
        tenant=order.tenant,
        actor=actor,
        action="order_email_resent",
        target_type="order",
        target_id=order.id,
        target_label=order.order_number or str(order.id),
        changes={"email_type": email_type, "via": via},
        request=request,
    )


def resend_order_email(
    order: Order,
    email_type: str,
    *,
    actor: AbstractBaseUser | AnonymousUser | None = None,
    request: HttpRequest | None = None,
) -> bool:
    """Verstuur een order-mail opnieuw met fail-closed business-rule check.

    Fail-closed: type moet in RESENDABLE_EMAIL_TYPES, en er moet eerder een
    EmailDeliveryLog van dit type voor deze order bestaan (anders past het
    type niet bij de order). Activity-log alleen bij succesvolle verzending.

    Types met een renderer in MAIL_TYPE_REGISTRY gaan via de email-queue
    (garantie + dead-letter, verse idempotency-key); de rest blijft de directe
    `send_*`-weg. Zie docs/features/mail-communicatiesysteem.md.
    """
    if email_type not in _RESENDABLE_EMAIL_TYPES:
        raise ResendNotAllowed(
            f"email_type {email_type!r} is niet herzendbaar"
            f" (toegestaan: {', '.join(RESENDABLE_EMAIL_TYPES)})"
        )

    from gifts.services.mail_policy import GIFT_NO_ROUTINE_MAIL, order_gets_mail

    if not order_gets_mail(order, email_type):
        raise ResendNotAllowed(GIFT_NO_ROUTINE_MAIL)

    has_prior = EmailDeliveryLog.objects.filter(
        tenant=order.tenant, order_id=order.id, email_type=email_type
    ).exists()
    if not has_prior:
        raise ResendNotAllowed(
            f"email_type {email_type!r} hoort niet bij order {order.id}: "
            "geen eerdere bezorging van dit type"
        )

    # Geregistreerde types lopen via de email-queue (garantie + dead-letter).
    # Niet-geregistreerde types (of een type zonder recipient) vallen terug op
    # de directe weg; die flippen vanzelf mee zodra hun renderer in
    # MAIL_TYPE_REGISTRY staat (C7a-c).
    if email_type in MAIL_TYPE_REGISTRY and _enqueue_resend(order, email_type):
        _log_resent(order, email_type, via="queue", actor=actor, request=request)
        return True

    send_func = _get_send_func(email_type)
    success = send_func(order)
    if success:
        _log_resent(order, email_type, via="direct", actor=actor, request=request)
    return success


def reactivate_customer_email(
    customer: Customer,
    *,
    actor: AbstractBaseUser | AnonymousUser | None = None,
    request: HttpRequest | None = None,
) -> bool:
    """Reset email_invalid + verwijder uit Mailgun-suppression. Fail-closed.

    Volgorde: eerst suppression-verwijdering, dan PAS flag-reset. Bij False
    van remove_from_suppression_list returnt deze functie False zonder iets
    te wijzigen (geen "succes"-claim, geen activity-log). Klant zonder
    e-mailadres -> ReactivateNotAllowed. Verstuurt niets.
    Zie docs/features/mail-communicatiesysteem.md voor de volledige uitleg.
    """
    if not customer.email:
        raise ReactivateNotAllowed(f"Klant {customer.id} heeft geen e-mailadres om te reactiveren")

    if not remove_from_suppression_list(customer.tenant, customer.email):
        return False

    customer.email_invalid = False
    customer.email_invalid_reason = ""
    customer.email_invalid_at = None
    customer.save(update_fields=["email_invalid", "email_invalid_reason", "email_invalid_at"])

    log_activity(
        tenant=customer.tenant,
        actor=actor,
        action="customer_email_reactivated",
        target_type="customer",
        target_id=customer.id,
        target_label=customer.email,
        request=request,
    )

    return True
