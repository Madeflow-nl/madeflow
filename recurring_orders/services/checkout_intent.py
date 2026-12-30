"""Opslag en terminale toestandsovergangen voor checkout-herhaalintenties."""

from __future__ import annotations

import secrets
from datetime import date, datetime
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext

from core.logging import get_logger
from core.services.activity_log import log_activity
from orders.models import Order
from recurring_orders.models import (
    INTENT_STATUS_ACTIVATED,
    INTENT_STATUS_AWAITING_ACTIVATION,
    INTENT_STATUS_EXPIRED,
    INTENT_STATUS_PENDING,
    INTENT_STATUS_REJECTED,
    OrderSchedule,
    RecurringCheckoutIntent,
)
from recurring_orders.services.temporary_location import temporary_location_refusal

logger = get_logger(__name__)


class CheckoutIntentValidationError(Exception):
    """De intentie of gevraagde toestandsovergang schendt een businessregel."""


def save_checkout_intent(
    *,
    tenant: Any,
    source_order: Order,
    frequency: str,
    weekday_mask: list[int],
    interval_days: int | None,
    start_date: date,
    payment_method: str = "",
    actor_user: Any,
    consent_snapshot: dict[str, object] | None = None,
    consent_ip: str | None = None,
    requires_activation: bool = False,
) -> RecurringCheckoutIntent:
    """Bewaar één pending intentie; gelijke replay leest, afwijkende replay faalt.

    Het toestemmingsbewijs (``consent_snapshot``, ``consent_ip``) wordt alleen bij het
    aanmaken vastgelegd; een replay laat het eerste bewijs staan. ``requires_activation``
    (gast) hoort bij de order en wijzigt bij een replay niet.
    """
    if source_order.tenant_id != tenant.id:
        raise CheckoutIntentValidationError("Bronorder behoort tot een andere bakkerij.")
    if source_order.customer_id is None:
        raise CheckoutIntentValidationError("Bronorder heeft geen klant.")
    if start_date < timezone.localdate():
        # Service-vangnet naast de serializer (ADR-0002 regel 2); bij activatie geldt
        # deze regel bewust niet meer (checkout_activation schuift dan door).
        raise CheckoutIntentValidationError("De vaste dag mag niet in het verleden liggen.")

    normalized_mask = sorted(weekday_mask)
    requested = (frequency, tuple(normalized_mask), interval_days, start_date, payment_method)
    with transaction.atomic():
        locked_order: Order = (
            Order.objects.for_tenant(tenant).select_for_update().get(pk=source_order.pk)
        )
        _refuse_gift_order(tenant, locked_order)
        existing: RecurringCheckoutIntent | None = (
            RecurringCheckoutIntent.objects.for_tenant(tenant)
            .filter(source_order=locked_order)
            .first()
        )
        if existing is not None:
            current = (
                existing.frequency,
                tuple(existing.weekday_mask),
                existing.interval_days,
                existing.start_date,
                existing.payment_method,
            )
            if current != requested:
                raise CheckoutIntentValidationError(
                    "Voor deze bronorder bestaat al een andere herhaalintentie."
                )
            return existing

        # Alleen bij aanmaken: een bestaande intentie is al langs deze regel gekomen.
        location_refusal = temporary_location_refusal(source_order.pickup_location)
        if location_refusal is not None:
            raise CheckoutIntentValidationError(location_refusal)
        # Vangnet van de buitendeur in de checkout-serializer: de gekozen dag moet kunnen,
        # anders betaalt de klant voor een vaste bestelling die nooit levert.
        from recurring_orders.services.eerste_dag import fout_eerste_dag

        fout = fout_eerste_dag(locked_order, start_date, frequency, normalized_mask)
        if fout:
            raise CheckoutIntentValidationError(fout)

        intent = RecurringCheckoutIntent(
            tenant=tenant,
            customer_id=locked_order.customer_id,
            source_order=locked_order,
            frequency=frequency,
            weekday_mask=normalized_mask,
            interval_days=interval_days,
            start_date=start_date,
            payment_method=payment_method,
            consent_snapshot=consent_snapshot or {},
            consent_ip=consent_ip,
            requires_activation=requires_activation,
        )
        try:
            intent.full_clean()
        except ValidationError as exc:
            raise CheckoutIntentValidationError("; ".join(exc.messages)) from exc
        intent.save()

    try:
        log_activity(
            tenant=intent.tenant,
            actor=actor_user,
            action="recurring_checkout_intent_created",
            target_type="recurring_checkout_intent",
            target_id=intent.pk,
            target_label=intent.source_order.order_number or str(intent.source_order_id),
        )
    except Exception:
        logger.exception("checkout_recurring_intent_activity_log_failed", intent_id=intent.pk)
    return intent


def _refuse_gift_order(tenant: Any, order: Order) -> None:
    """Vangnet: de opgeslagen cadeaubinding telt, niet alleen een code in de request."""
    from gifts.models import GiftGrant
    from gifts.services.quote import GIFT_NO_RECURRING

    if GiftGrant.objects.filter(tenant=tenant, order=order).exists():
        raise CheckoutIntentValidationError(gettext(GIFT_NO_RECURRING))


#: Vanuit welke status elke doelstatus bereikbaar is. Alles wat hier niet staat is
#: terminaal: ``activated``, ``rejected`` en ``expired`` veranderen nooit meer.
_ALLOWED_FROM: dict[str, frozenset[str]] = {
    INTENT_STATUS_ACTIVATED: frozenset({INTENT_STATUS_PENDING, INTENT_STATUS_AWAITING_ACTIVATION}),
    INTENT_STATUS_REJECTED: frozenset({INTENT_STATUS_PENDING}),
    INTENT_STATUS_AWAITING_ACTIVATION: frozenset({INTENT_STATUS_PENDING}),
    INTENT_STATUS_EXPIRED: frozenset({INTENT_STATUS_AWAITING_ACTIVATION}),
}


def _transition(
    intent: RecurringCheckoutIntent,
    target: str,
    schedule: OrderSchedule | None = None,
    expires_at: datetime | None = None,
) -> RecurringCheckoutIntent:
    if intent.pk is None:
        raise CheckoutIntentValidationError("Checkoutintentie is nog niet opgeslagen.")
    if target not in _ALLOWED_FROM:
        raise CheckoutIntentValidationError("Onbekende checkoutintentiestatus.")
    with transaction.atomic():
        locked: RecurringCheckoutIntent = (
            RecurringCheckoutIntent.objects.for_tenant(intent.tenant)
            .select_for_update()
            .select_related("source_order", "customer")
            .get(pk=intent.pk)
        )
        if locked.status == target:
            if target in _SCHEDULE_TARGETS and (
                schedule is None or locked.activated_schedule_id != schedule.pk
            ):
                raise CheckoutIntentValidationError("Checkoutintentie is al anders geactiveerd.")
            return locked
        if locked.status not in _ALLOWED_FROM[target]:
            raise CheckoutIntentValidationError("Terminale checkoutintentie kan niet wijzigen.")

        update_fields = [
            "status",
            "updated_at",
            *_apply_target(locked, target, schedule, expires_at),
        ]
        locked.status = target
        try:
            locked.full_clean()
        except ValidationError as exc:
            raise CheckoutIntentValidationError("; ".join(exc.messages)) from exc
        # audit: geen gebruikersactie, maar server-side betaaluitkomst; structured log hieronder.
        locked.save(update_fields=update_fields)

    logger.info("checkout_recurring_intent_transitioned", intent_id=locked.pk, status=target)
    return locked


_SCHEDULE_TARGETS = frozenset({INTENT_STATUS_ACTIVATED, INTENT_STATUS_AWAITING_ACTIVATION})


def _apply_target(
    locked: RecurringCheckoutIntent,
    target: str,
    schedule: OrderSchedule | None,
    expires_at: datetime | None,
) -> list[str]:
    """Zet de velden die bij ``target`` horen; geeft de gewijzigde veldnamen terug."""
    now = timezone.now()
    if target == INTENT_STATUS_REJECTED:
        locked.rejected_at = now
        return ["rejected_at"]
    if target == INTENT_STATUS_EXPIRED:
        return []

    if schedule is None or (
        schedule.tenant_id != locked.tenant_id
        or schedule.customer_id != locked.customer_id
        or schedule.template_order_id != locked.source_order_id
    ):
        raise CheckoutIntentValidationError("Schedule hoort niet bij deze checkoutintentie.")
    if target == INTENT_STATUS_AWAITING_ACTIVATION:
        if not locked.requires_activation or expires_at is None:
            raise CheckoutIntentValidationError("Deze checkoutintentie wacht niet op activatie.")
        locked.activated_schedule = schedule
        locked.activation_expires_at = expires_at
        locked.activation_stamp = secrets.token_urlsafe(24)
        return ["activated_schedule", "activation_expires_at", "activation_stamp"]

    # Besluit B3: een gastwens wordt nooit actief zonder de klik in de mail.
    if locked.requires_activation and locked.status != INTENT_STATUS_AWAITING_ACTIVATION:
        raise CheckoutIntentValidationError(
            "Deze vaste bestelling start pas na bevestiging via de mail."
        )
    if locked.activated_schedule_id is not None and locked.activated_schedule_id != schedule.pk:
        raise CheckoutIntentValidationError("Schedule hoort niet bij deze checkoutintentie.")
    locked.activated_schedule = schedule
    locked.activated_at = now
    return ["activated_schedule", "activated_at"]


def activate_checkout_intent(
    intent: RecurringCheckoutIntent,
    schedule: OrderSchedule,
) -> RecurringCheckoutIntent:
    """Markeer exact eenmaal als geactiveerd voor dezelfde bronorder.

    Vanuit ``pending``, of vanuit ``awaiting_activation`` met precies de klaargezette
    herhaling. Een intentie met ``requires_activation`` gaat nooit direct vanuit
    ``pending`` naar actief.
    """
    return _transition(intent, INTENT_STATUS_ACTIVATED, schedule)


def reject_checkout_intent(intent: RecurringCheckoutIntent) -> RecurringCheckoutIntent:
    """Markeer pending exact eenmaal als definitief afgewezen."""
    return _transition(intent, INTENT_STATUS_REJECTED)


def mark_awaiting_activation(
    intent: RecurringCheckoutIntent,
    schedule: OrderSchedule,
    *,
    expires_at: datetime,
) -> RecurringCheckoutIntent:
    """Betaalde gastwens wacht op de klik in de mail.

    Waarheids-contract: alleen vanuit ``pending`` en alleen bij
    ``requires_activation``. Koppelt de klaargezette, inactieve herhaling, zet de
    termijn en een verse stempel voor de activatielink. Idempotent: een herhaalde
    aanroep met dezelfde herhaling laat stempel en termijn staan. Muteert de
    herhaling zelf niet en verstuurt geen mail.
    """
    return _transition(intent, INTENT_STATUS_AWAITING_ACTIVATION, schedule, expires_at)


def expire_intent(intent: RecurringCheckoutIntent) -> RecurringCheckoutIntent:
    """Wachtende gastwens vervalt definitief.

    Waarheids-contract: alleen vanuit ``awaiting_activation``; idempotent. De
    gekoppelde herhaling blijft als spoor staan. Stopt de herhaling niet en trekt
    geen machtiging in: dat doet de aanroeper (``revoke_activation_mandate``).
    """
    return _transition(intent, INTENT_STATUS_EXPIRED)
