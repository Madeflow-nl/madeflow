"""Resend-service voor een pre-send dead-letter (mail-queue nooit-kwijt COMMIT_5a).

Een dead-letter is een mail die NOOIT bij Mailgun aankwam (pre-send). Hij heeft
dus geen `EmailDeliveryLog` en past niet op `resend.py` (dat is post-send + de
oude directe send). Resenden = de mail opnieuw in de queue zetten met de
opgeslagen sleutel.

Business-rule in twee lagen (ADR-0002): de DRF-serializer is de buitendeur (nette
400), deze service is het fail-closed vangnet voor callers die de serializer
overslaan (shell, management-command).

Waarheids-contract:
- Idempotency-safe: wist eerst de stale `pending:`-claim (anders skipt de nieuwe
  task), zet daarna `resolved_at` zodat een tweede klik wordt geweigerd.
- Weigert (`DeadLetterResendNotAllowed`) bij een al opgeloste rij, een
  geannuleerde order, een afgemelde ontvanger of een routinemail van een
  cadeauorder - geen halve actie, geen mail.
- Taal (COMMIT_71): een vastgelegde mailcontext (`communication_context_id` in de
  opgeslagen `context_ids`) gaat als dezelfde `CommunicationContext` opnieuw mee,
  dus de mail komt in de oorspronkelijke taal, ook als de klant intussen een andere
  taal koos. Een referentie die niet (meer) bij deze tenant, dit event en deze
  ontvanger hoort, weigert de resend. Zonder referentie: oude payload, NL.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from django.utils import timezone

from core.constants import ORDER_STATUS_CANCELLED
from core.services.activity_log import log_activity
from gifts.services.mail_policy import GIFT_NO_ROUTINE_MAIL, order_gets_mail
from notifications.communication_models import CommunicationContext, normalize_recipient
from notifications.email_queue.enqueue import enqueue
from notifications.email_queue.render_language import CONTEXT_REF_KEY, LEGACY_LANGUAGE
from notifications.email_queue.tasks import clear_idempotency_claim
from notifications.services.preferences import customer_wants

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
    from django.http import HttpRequest

    from notifications.models import FailedOutboundEmail
    from orders.models import Order


class DeadLetterResendNotAllowed(ValueError):
    """Resend-verzoek voor een dead-letter voldoet niet aan de business-rule."""


def _order_for(failed: FailedOutboundEmail) -> Order | None:
    """De order achter een dead-letter (tenant-gescoped), of None bij niet-order-mail."""
    order_id = (failed.context_ids or {}).get("order_id")
    if not order_id:
        return None
    from orders.models import Order

    order = Order.objects.for_tenant(failed.tenant).filter(pk=order_id).first()
    return cast("Order | None", order)


CONTEXT_ONBEKEND = "De taal van deze mail is niet meer te herleiden; niet opnieuw versturen."
CONTEXT_UIT = "Meertalige mail staat uit; deze mail kan nu niet opnieuw."


def _opgeslagen_context(failed: FailedOutboundEmail) -> tuple[bool, CommunicationContext | None]:
    """(had een referentie, de bijbehorende context of None als die niet klopt)."""
    ref = (failed.context_ids or {}).get(CONTEXT_REF_KEY)
    if ref is None:
        return False, None
    if type(ref) is not int or ref <= 0:
        return True, None
    context = CommunicationContext.objects.filter(
        tenant_id=failed.tenant_id,
        pk=ref,
        event_key=failed.idempotency_key,
        recipient=normalize_recipient(failed.recipient),
    ).first()
    return True, context


def _taal_blokkade(failed: FailedOutboundEmail) -> str | None:
    """Reden waarom de vastgelegde taal een resend nu tegenhoudt, of None."""
    from django.conf import settings

    had_ref, context = _opgeslagen_context(failed)
    if had_ref and context is None:
        return CONTEXT_ONBEKEND
    if (
        context is not None
        and context.language != LEGACY_LANGUAGE
        and not getattr(settings, "MAIL_CONTEXT_EMISSION", False)
    ):
        return CONTEXT_UIT
    return None


def resend_block_reason(failed: FailedOutboundEmail) -> str | None:
    """De reden waarom resenden NIET mag (user-taal), of None als het mag.

    Eén bron voor de business-rule, gedeeld door de serializer (buitendeur, nette
    400) en `resend_dead_letter` (fail-closed vangnet) - ADR-0002 twee lagen.
    """
    if failed.resolved_at is not None:
        return "Deze mail is al opgelost."
    taal = _taal_blokkade(failed)
    if taal is not None:
        return taal
    order = _order_for(failed)
    if order is not None and order.status == ORDER_STATUS_CANCELLED:
        return "De order is geannuleerd; geen mail versturen."
    if order is not None and not order_gets_mail(order, failed.mail_type):
        return GIFT_NO_ROUTINE_MAIL
    if (
        order is not None
        and order.customer_id
        and not customer_wants(failed.mail_type, order.customer)
    ):
        return "De ontvanger is afgemeld voor dit type mail."
    return None


def resend_dead_letter(
    failed: FailedOutboundEmail,
    *,
    actor: AbstractBaseUser | AnonymousUser | None = None,
    request: HttpRequest | None = None,
) -> None:
    """Zet een niet-verzonden mail opnieuw in de wachtrij; idempotent + fail-closed."""
    blocker = resend_block_reason(failed)
    if blocker is not None:
        raise DeadLetterResendNotAllowed(blocker)

    # Wis de stale claim, dan re-enqueue met dezelfde sleutel (geen dubbele mail
    # want `resolved_at` blokkeert een tweede resend hieronder).
    # De referentie gaat niet als losse sleutel mee (enqueue weigert dat), maar als
    # dezelfde vastgelegde context: zelfde event, zelfde taal.
    _, context = _opgeslagen_context(failed)
    context_ids = {
        key: value for key, value in (failed.context_ids or {}).items() if key != CONTEXT_REF_KEY
    }
    clear_idempotency_claim(failed.tenant_id, failed.idempotency_key)
    enqueue(
        tenant_id=failed.tenant_id,
        mail_type=failed.mail_type,
        recipient=failed.recipient,
        context_ids=context_ids,
        idempotency_key=failed.idempotency_key,
        communication_context=context,
    )

    failed.resolved_at = timezone.now()
    failed.save(update_fields=["resolved_at"])

    log_activity(
        tenant=failed.tenant,
        actor=actor,
        action="mail_dead_letter_resent",
        target_type="failed_outbound_email",
        target_id=failed.pk,
        target_label=failed.recipient,
        changes={"mail_type": failed.mail_type},
        request=request,
    )
