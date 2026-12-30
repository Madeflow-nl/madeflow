"""Herinneren en laten vervallen van een vaste bestelling als gast (cron, elk uur).

Na betalen wacht de wens 72 uur op de klik. Op 48 uur gaat er één herinnering met
dezelfde link (de eerste mail belooft "tot 72 uur"); op 72 uur trekken we de machtiging in en laten we de wens vervallen.
Een derde ronde ruimt gast-machtigingen op die bleven hangen (bijvoorbeeld een
intrekking die bij Mollie mislukte nadat de klant al op zijn eigen machtiging liep).

Race-vrij tegen de klik: elke stap werkt op de gelockte intentie en toetst de stand
opnieuw; ``activate_guest_recurring`` lockt dezelfde rij.

Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from django.db import transaction

from core.logging import get_logger
from recurring_orders.models import (
    INTENT_STATUS_AWAITING_ACTIVATION,
    RecurringCheckoutIntent,
)

logger = get_logger(__name__)

#: De herinnering gaat een dag voor het verval uit: 48 uur na betalen.
REMINDER_BEFORE_EXPIRY = timedelta(hours=24)
REASON_EXPIRED = "Niet bevestigd binnen 72 uur."


@dataclass
class ActivationRunStats:
    """Wat één run per bakkerij deed (of in een dry-run zou doen)."""

    reminded: list[int] = field(default_factory=list)
    expired: list[int] = field(default_factory=list)
    retry: list[int] = field(default_factory=list)
    swept: list[int] = field(default_factory=list)


def process_guest_activations(tenant: Any, now: datetime, *, dry_run: bool) -> ActivationRunStats:
    """Eén bakkerij: herinneren, laten vervallen, opruimen.

    Waarheids-contract: een fout bij één wens stopt de rest niet (gelogd). In een
    dry-run wordt niets gemuteerd, niets verstuurd en Mollie niet aangeroepen; de
    stats tonen wat er zou gebeuren.
    """
    stats = ActivationRunStats()
    base = RecurringCheckoutIntent.objects.for_tenant(tenant).filter(
        status=INTENT_STATUS_AWAITING_ACTIVATION, requires_activation=True
    )
    herinneren = base.filter(
        activation_reminder_sent_at__isnull=True,
        activation_expires_at__gt=now,
        activation_expires_at__lte=now + REMINDER_BEFORE_EXPIRY,
    )
    for intent_id in herinneren.order_by("pk").values_list("pk", flat=True):
        _safely(stats.reminded, intent_id, lambda i=intent_id: dry_run or _remind(tenant, i, now))
    for intent_id in (
        base.filter(activation_expires_at__lte=now).order_by("pk").values_list("pk", flat=True)
    ):
        _safely(
            stats.expired, intent_id, lambda i=intent_id: dry_run or _expire(tenant, i, now, stats)
        )
    stats.swept = [] if dry_run else sweep_orphan_activation_mandates(tenant)
    if not dry_run:
        stats.swept += close_stuck_pending_guest_intents(tenant, now)
    return stats


def _safely(bucket: list[int], intent_id: int, action: Any) -> None:
    try:
        if action():
            bucket.append(intent_id)
    except Exception:  # noqa: BLE001 - één wens mag de ronde niet stoppen
        logger.exception("guest_activation_cron_failed", intent_id=intent_id)


def _remind(tenant: Any, intent_id: int, now: datetime) -> bool:
    from recurring_orders.services.guest_activation_mail import (
        MAIL_REMINDER,
        enqueue_guest_activation_mail,
    )

    with transaction.atomic():
        intent = (
            RecurringCheckoutIntent.objects.for_tenant(tenant)
            .select_for_update()
            .select_related("customer", "tenant")
            .get(pk=intent_id)
        )
        if (
            intent.status != INTENT_STATUS_AWAITING_ACTIVATION
            or intent.activation_reminder_sent_at is not None
            or intent.activation_expires_at is None
            or intent.activation_expires_at <= now
        ):
            return False
        # audit: geen gebruikersactie - geplande herinnering. De stempel blijft gelijk: de link uit
        # de eerste mail belooft "tot 72 uur" en moet dus tot de termijn blijven werken.
        intent.activation_reminder_sent_at = now
        intent.save(update_fields=["activation_reminder_sent_at", "updated_at"])
        enqueue_guest_activation_mail(intent, MAIL_REMINDER)
    return True


def _expire(tenant: Any, intent_id: int, now: datetime, stats: ActivationRunStats) -> bool:
    from payments.services_direct_debit_revoke import (
        REVOKE_REFUSED,
        REVOKE_RETRY,
        close_guest_activation,
    )
    from recurring_orders.services.guest_activation_mail import (
        MAIL_NOT_STARTED,
        enqueue_guest_activation_mail,
    )

    with transaction.atomic():
        intent = (
            RecurringCheckoutIntent.objects.for_tenant(tenant)
            .select_for_update()
            .select_related("customer", "tenant")
            .get(pk=intent_id)
        )
        if intent.status != INTENT_STATUS_AWAITING_ACTIVATION or (
            intent.activation_expires_at is not None and intent.activation_expires_at > now
        ):
            return False
        # audit: geen gebruikersactie - termijn verstreken; close_guest_activation logt de intrekking.
        outcome = close_guest_activation(intent, reason=REASON_EXPIRED)
        if outcome in (REVOKE_RETRY, REVOKE_REFUSED):
            stats.retry.append(intent_id)
            return False
        enqueue_guest_activation_mail(intent, MAIL_NOT_STARTED)
    return True


#: Een betaalde gastwens die zo lang op pending blijft, is niet meer klaar te zetten.
STUCK_PENDING_AFTER = timedelta(hours=24)


def close_stuck_pending_guest_intents(tenant: Any, now: datetime) -> list[int]:
    """Trek de machtiging in van een betaalde gastwens die op pending bleef hangen.

    Waarheids-contract: alleen wensen met activatieplicht op ``pending`` waarvan de
    bronorder langer dan ``STUCK_PENDING_AFTER`` geleden betaald is (het klaarzetten na
    de webhook faalde). Eerst Mollie intrekken; alleen als dat lukte (of er niets in te
    trekken viel) gaat de wens naar ``rejected``. Geen mail: de klant kreeg zijn gewone
    orderbevestiging en is nooit iets beloofd. Geeft de ids van de afgesloten wensen.
    """
    from payments.services_direct_debit_revoke import (
        REVOKE_ALREADY,
        REVOKE_LOCAL_ONLY,
        REVOKE_REVOKED,
        mandate_for_intent,
        revoke_activation_mandate,
    )
    from recurring_orders.services.checkout_intent import reject_checkout_intent

    afgesloten: list[int] = []
    hangend = (
        RecurringCheckoutIntent.objects.for_tenant(tenant)
        .filter(
            status="pending",
            requires_activation=True,
            source_order__payments__status="paid",
            source_order__payments__paid_at__lt=now - STUCK_PENDING_AFTER,
        )
        .distinct()
        .order_by("pk")
    )
    for intent in hangend:
        try:
            with transaction.atomic():
                # audit: geen gebruikersactie - opruimronde; intrekken logt op de machtiging.
                mandate = mandate_for_intent(intent)
                uitkomst = (
                    REVOKE_LOCAL_ONLY
                    if mandate is None
                    else revoke_activation_mandate(mandate, reason="Wens bleef hangen na betalen.")
                )
                if uitkomst not in (REVOKE_REVOKED, REVOKE_LOCAL_ONLY, REVOKE_ALREADY):
                    continue
                reject_checkout_intent(intent)
                afgesloten.append(intent.pk)
        except Exception:  # noqa: BLE001 - één wens mag de ronde niet stoppen
            logger.exception("guest_activation_stuck_pending_failed", intent_id=intent.pk)
    return afgesloten


def sweep_orphan_activation_mandates(tenant: Any) -> list[int]:
    """Trek gast-machtigingen in waarvan de wens niet meer wacht.

    Waarheids-contract: alleen machtigingen op ``awaiting_activation`` waarvan de
    bijbehorende wens al geactiveerd, afgewezen of vervallen is. Die kunnen nooit
    meer geldig worden; intrekken voorkomt dat er bij Mollie iets blijft staan.
    Geeft de ids die nu echt zijn ingetrokken.
    """
    from payments.models import DirectDebitMandate
    from payments.services_direct_debit_revoke import (
        REVOKE_LOCAL_ONLY,
        REVOKE_REVOKED,
        revoke_activation_mandate,
    )

    ingetrokken: list[int] = []
    wezen = (
        DirectDebitMandate.objects.for_tenant(tenant)
        .filter(status=DirectDebitMandate.STATUS_AWAITING_ACTIVATION)
        .exclude(
            first_payment__order__recurring_checkout_intent__status=INTENT_STATUS_AWAITING_ACTIVATION
        )
        .exclude(first_payment__order__recurring_checkout_intent__status="pending")
        .order_by("pk")
    )
    for mandate in wezen:
        try:
            if revoke_activation_mandate(mandate, reason="Wens wacht niet meer.") in (
                REVOKE_REVOKED,
                REVOKE_LOCAL_ONLY,
            ):
                ingetrokken.append(mandate.pk)
        except Exception:  # noqa: BLE001 - één machtiging mag de ronde niet stoppen
            logger.exception("guest_activation_sweep_failed", mandate_id=mandate.pk)
    return ingetrokken
