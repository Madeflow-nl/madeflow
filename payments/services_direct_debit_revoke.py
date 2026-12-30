"""Een gast-machtiging bij Mollie intrekken als de vaste bestelling niet start.

Een gast betaalt in de checkout de eerste bestelling als eerste incassobetaling;
daarmee bestaat de machtiging bij Mollie al. Komt de klik in de mail niet (72 uur),
kan activeren niet, of had het klantrecord al een eigen geldige machtiging, dan
trekken we de nieuwe machtiging in. Zo kan er nooit op worden afgeschreven.

Fail-closed: mislukt de Mollie-call, dan blijft de machtiging op
``awaiting_activation`` staan (die schrijft nergens af) en probeert de volgende
cron-run het opnieuw. Na drie mislukte pogingen gaat er een fout naar Sentry.

Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import sentry_sdk
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.utils import timezone
from mollie.api.error import Error as MollieError
from mollie.api.error import NotFoundError

from core.logging import get_logger
from payments.models import DirectDebitMandate
from payments.services_direct_debit_checkout import is_checkout_first_payment

if TYPE_CHECKING:
    from recurring_orders.models import RecurringCheckoutIntent

logger = get_logger(__name__)

REVOKE_REVOKED = "revoked"
REVOKE_ALREADY = "already"
REVOKE_LOCAL_ONLY = "local_only"
REVOKE_RETRY = "retry"
REVOKE_REFUSED = "refused"

#: Na zoveel mislukte Mollie-pogingen gaat er een fout naar Sentry.
MAX_REVOKE_ATTEMPTS = 3


def revoke_activation_mandate(mandate: DirectDebitMandate, *, reason: str) -> str:
    """Trek een gast-machtiging in: eerst bij Mollie, dan pas lokaal.

    Waarheids-contract (elke uitkomst is een ``REVOKE_*``-constante):
    - ``refused``: de machtiging is geen checkout-machtiging op
      ``awaiting_activation``. Een geldige, wachtende of andere machtiging wordt hier
      nooit aangeraakt.
    - ``already``: stond al op ``revoked``; niets gedaan.
    - ``local_only``: nog geen Mollie-mandaat-id (webhook nog niet binnen); alleen
      lokaal ``revoked``. Een latere webhook trekt hem meteen in
      (``revoke_late_mandate``).
    - ``revoked``: Mollie heeft hem verwijderd (of kende hem al niet meer, 404), en
      lokaal staat hij op ``revoked``.
    - ``retry``: Mollie deed het niet; status blijft ``awaiting_activation``, de
      pogingenteller loopt op.
    """
    fresh = DirectDebitMandate.objects.for_tenant(mandate.tenant).get(pk=mandate.pk)
    if fresh.status == DirectDebitMandate.STATUS_REVOKED:
        return REVOKE_ALREADY
    if fresh.status != DirectDebitMandate.STATUS_AWAITING_ACTIVATION or not (
        fresh.first_payment is not None and is_checkout_first_payment(fresh.first_payment)
    ):
        logger.warning(
            "activation_mandate_revoke_refused", mandate_id=fresh.pk, status=fresh.status
        )
        return REVOKE_REFUSED
    if not fresh.mollie_mandate_id:
        _mark_revoked(fresh, reason)
        return REVOKE_LOCAL_ONLY
    try:
        _delete_at_mollie(fresh)
    except (MollieError, ImproperlyConfigured) as exc:
        _count_failed_attempt(fresh, exc)
        return REVOKE_RETRY
    _mark_revoked(fresh, reason)
    return REVOKE_REVOKED


def revoke_checkout_mandate_zonder_herhaling(mandate: DirectDebitMandate, *, reason: str) -> str:
    """Trek een geldige checkout-machtiging in waar geen vaste bestelling op leunt.

    Voor een ingelogde klant wiens betaalde checkoutwens niet kon starten (keuze 5
    okt): de eerste betaling maakte de machtiging al geldig, maar er komt geen vaste
    bestelling. Waarheids-contract (``REVOKE_*``):
    - ``refused``: geen machtiging uit een checkout-eerste-betaling, of er leunt iets op
      (een herhaling aan deze machtiging, of een andere lopende of wachtende
      incasso-herhaling van de klant: één machtiging dekt al zijn vaste bestellingen).
    - ``already`` / ``local_only`` / ``revoked`` / ``retry``: als `revoke_activation_mandate`
      (eerst bij Mollie, dan lokaal); bij ``retry`` blijft hij geldig en zegt de
      bakkersmail dat (geen pogingenteller: dit pad draait één keer).
    """
    from django.db.models import Q

    from recurring_orders.models import OrderSchedule

    fresh = DirectDebitMandate.objects.for_tenant(mandate.tenant).get(pk=mandate.pk)
    if fresh.status == DirectDebitMandate.STATUS_REVOKED:
        return REVOKE_ALREADY
    if fresh.first_payment is None or not is_checkout_first_payment(fresh.first_payment):
        return REVOKE_REFUSED
    leunt = fresh.schedule_id is not None or (
        OrderSchedule.objects.for_tenant(fresh.tenant)
        .filter(customer_id=fresh.customer_id, template__payment_method="direct_debit")
        .filter(Q(is_active=True) | Q(awaiting_confirmation=True))
        .exists()
    )
    if leunt:
        logger.info("checkout_mandate_revoke_refused_in_use", mandate_id=fresh.pk)
        return REVOKE_REFUSED
    if not fresh.mollie_mandate_id:
        _mark_revoked(fresh, reason)
        return REVOKE_LOCAL_ONLY
    try:
        _delete_at_mollie(fresh)
    except (MollieError, ImproperlyConfigured):
        logger.exception("checkout_mandate_revoke_failed", mandate_id=fresh.pk)
        return REVOKE_RETRY
    _mark_revoked(fresh, reason)
    return REVOKE_REVOKED


def revoke_late_mandate(payment: Any, mollie_payment: Any) -> bool:
    """Webhook na lokaal intrekken: leg het mandaat-id vast en trek hem meteen in.

    Waarheids-contract: alleen voor een checkout-machtiging die lokaal al
    ``revoked`` staat zonder Mollie-id. De lokale status blijft ``revoked`` (die
    schrijft nooit af); lukt de Mollie-call niet, dan telt de poging en gaat er meteen
    een fout naar Sentry, want er komt geen cron-run meer langs. ``True`` als er iets
    te doen was.
    """
    mandate = getattr(payment, "mandate_request", None)
    if (
        mandate is None
        or mandate.status != DirectDebitMandate.STATUS_REVOKED
        or mandate.mollie_mandate_id
        or not is_checkout_first_payment(payment)
    ):
        return False
    mandate_id = str(getattr(mollie_payment, "mandate_id", None) or "")
    if not mandate_id:
        return False
    # audit: geen gebruikersactie - webhook ruimt een al ingetrokken machtiging bij Mollie op.
    mandate.mollie_mandate_id = mandate_id
    mandate.save(update_fields=["mollie_mandate_id", "updated_at"])
    try:
        _delete_at_mollie(mandate)
    except (MollieError, ImproperlyConfigured) as exc:
        _count_failed_attempt(mandate, exc, alert_now=True)
    return True


def close_guest_activation(intent: RecurringCheckoutIntent, *, reason: str) -> str:
    """De vaste bestelling van een gast start niet: machtiging in, wens vervallen.

    Waarheids-contract: trekt de machtiging van deze intentie in
    (``revoke_activation_mandate``). Alleen als dat gelukt is (of er niets in te
    trekken viel) gaat de intentie naar ``expired``; de klaargezette herhaling bleef
    al inactief en blijft als spoor staan. Bij ``retry`` of ``refused`` verandert de
    intentie niet, zodat een volgende run het opnieuw kan proberen. Verstuurt geen
    mail; dat doet de aanroeper.
    """
    from recurring_orders.services.checkout_intent import expire_intent

    mandate = mandate_for_intent(intent)
    outcome = (
        REVOKE_LOCAL_ONLY if mandate is None else revoke_activation_mandate(mandate, reason=reason)
    )
    if outcome in (REVOKE_RETRY, REVOKE_REFUSED):
        return outcome
    with transaction.atomic():
        expire_intent(intent)
    return outcome


def mandate_for_intent(intent: RecurringCheckoutIntent) -> DirectDebitMandate | None:
    """De gast-machtiging die bij de eerste betaling van deze intentie hoort, of None."""
    mandate: DirectDebitMandate | None = (
        DirectDebitMandate.objects.for_tenant(intent.tenant)
        .filter(first_payment__order_id=intent.source_order_id, customer_id=intent.customer_id)
        .exclude(status=DirectDebitMandate.STATUS_FAILED)
        .order_by("-created_at", "-pk")
        .first()
    )
    return mandate


def _delete_at_mollie(mandate: DirectDebitMandate) -> None:
    from payments.services import PaymentService

    customer_id = mandate.customer.mollie_customer_id
    if not customer_id:
        raise ImproperlyConfigured(
            "Klant heeft geen Mollie-klant-id; machtiging niet in te trekken."
        )
    service = PaymentService(tenant=mandate.tenant)
    try:
        mollie_customer = service.client.customers.get(customer_id)
        mollie_customer.mandates.delete(mandate.mollie_mandate_id)
    except NotFoundError:
        # Al weg bij Mollie (of de klant zelf): dat is precies wat we wilden.
        logger.info("activation_mandate_already_gone_at_mollie", mandate_id=mandate.pk)


def _mark_revoked(mandate: DirectDebitMandate, reason: str) -> None:
    from recurring_orders.services.mandate import log_mandate_activity

    mandate.status = DirectDebitMandate.STATUS_REVOKED
    mandate.last_failure_at = timezone.now()
    mandate.last_failure_reason = reason[:255]
    mandate.save(update_fields=["status", "last_failure_at", "last_failure_reason", "updated_at"])
    log_mandate_activity(mandate, None, "recurring_mandate_activation_revoked")


def _count_failed_attempt(
    mandate: DirectDebitMandate, exc: Exception, *, alert_now: bool = False
) -> None:
    mandate.revoke_attempts += 1
    mandate.save(update_fields=["revoke_attempts", "updated_at"])
    logger.warning(
        "activation_mandate_revoke_failed",
        mandate_id=mandate.pk,
        attempts=mandate.revoke_attempts,
        error=type(exc).__name__,
    )
    if alert_now or mandate.revoke_attempts == MAX_REVOKE_ATTEMPTS:
        sentry_sdk.capture_message(
            f"Machtiging {mandate.pk} niet in te trekken bij Mollie na "
            f"{mandate.revoke_attempts} poging(en)",
            level="error",
        )
