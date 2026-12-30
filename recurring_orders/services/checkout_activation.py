"""Server-side afwikkeling van duurzame checkout-herhaalintenties."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from functools import partial
from typing import Any

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.constants import ORDER_STATUS_READY_PICKUP, ORDER_STATUS_READY_SHIPPING
from core.logging import get_logger
from recurring_orders.models import (
    INTENT_STATUS_PENDING,
    OrderSchedule,
    RecurringCheckoutIntent,
)
from recurring_orders.schedule_helpers import first_run_after
from recurring_orders.services.checkout_intent import (
    CheckoutIntentValidationError,
    activate_checkout_intent,
    mark_awaiting_activation,
    reject_checkout_intent,
)
from recurring_orders.services.create import ScheduleValidationError, create_schedule
from recurring_orders.services.mandate import PAYMENT_METHOD_DIRECT_DEBIT, request_mandate

logger = get_logger(__name__)

_FAILED_OUTCOMES = frozenset({"failed", "cancelled", "expired"})
#: Hoe lang een betaalde gastwens op de klik in de mail wacht (productowner 13 sep 2026).
ACTIVATION_WINDOW = timedelta(hours=72)
_ACCEPTED_WITHOUT_PAYMENT = frozenset({"cod", "on_account"})
# `ready_shipping` hoort erbij sinds een bezorgbestelling ook een herhaling kan
# dragen: dat is de bezorg-tegenhanger van `ready_pickup`. Zonder die status viel
# het herstelpad op de bevestigingspagina weg zodra de bakker een bezorgorder op
# rekening op "klaar voor verzending" had gezet, en bleef de intentie eeuwig
# pending zonder dat er ooit een afspraak ontstond.
_SETTLED_ORDER_STATUSES = frozenset(
    {"processing", ORDER_STATUS_READY_PICKUP, ORDER_STATUS_READY_SHIPPING, "completed"}
)


def schedule_checkout_intent_outcome(order_id: int, outcome: str) -> None:
    """Verwerk de provideruitkomst pas nadat de betaaltransactie vastligt."""
    transaction.on_commit(partial(handle_checkout_intent_outcome, order_id, outcome))


def handle_checkout_intent_outcome(order_id: int, outcome: str) -> None:
    """Activeer of verwerp veilig; een fout raakt nooit order of betaling."""
    try:
        _handle_checkout_intent_outcome(order_id, outcome)
    except Exception:
        logger.exception(
            "checkout_recurring_intent_outcome_failed",
            order_id=order_id,
            outcome=outcome,
        )


@transaction.atomic
def _handle_checkout_intent_outcome(order_id: int, outcome: str) -> None:
    # tenant-unscoped: interne settle-hook met unieke order-pk; binding wordt hieronder gevalideerd.
    intent: RecurringCheckoutIntent | None = (
        RecurringCheckoutIntent.objects.select_for_update()
        .select_related("source_order", "customer")
        .filter(source_order_id=order_id)
        .first()
    )
    if intent is None:
        return
    _validate_binding(intent, order_id)

    if outcome in _FAILED_OUTCOMES:
        if intent.status == INTENT_STATUS_PENDING:
            reject_checkout_intent(intent)
        return
    # Alleen pending kan nog iets worden; wachtend, actief, afgewezen en vervallen zijn
    # al afgehandeld (een tweede webhook doet dus niets).
    if outcome != "paid" or intent.status != INTENT_STATUS_PENDING:
        return
    if not _order_is_settled(intent):
        raise CheckoutIntentValidationError("Bronorder is niet aantoonbaar afgehandeld.")
    if intent.requires_activation:
        if _has_usable_guest_mandate(intent):
            try:
                _prepare_guest_activation(intent)
            except GeenHaalbareStartError:
                _wijs_af_zonder_haalbare_start(intent)
            except ScheduleValidationError as exc:
                _wijs_af_zonder_haalbare_start(intent, reden=str(exc))
        else:
            # Geen machtiging om later geldig te maken (Mollie gaf geen id, of betaald via
            # een gewone betaling): dan geen belofte "bevestig je vaste bestelling".
            logger.warning("checkout_guest_intent_without_mandate", intent_id=intent.pk)
            reject_checkout_intent(intent)
        return

    schedule = _matching_existing_schedule(intent)
    if schedule is None:
        try:
            schedule = _create_schedule_from_intent(intent)
        except GeenHaalbareStartError:
            _wijs_af_zonder_haalbare_start(intent)
            return
        except ScheduleValidationError as exc:
            # Elke andere weigering bij het aanmaken (bijvoorbeeld incasso even niet klaar):
            # zichtbaar afwijzen met de reden, nooit stil op pending (koude blik 5 okt).
            _wijs_af_zonder_haalbare_start(intent, reden=str(exc))
            return
    activate_checkout_intent(intent, schedule)


def _has_usable_guest_mandate(intent: RecurringCheckoutIntent) -> bool:
    """Staat er een gast-machtiging klaar die na de klik geldig kan worden?"""
    from payments.models import DirectDebitMandate
    from payments.services_direct_debit_revoke import mandate_for_intent

    mandate = mandate_for_intent(intent)
    return bool(
        mandate is not None
        and mandate.status == DirectDebitMandate.STATUS_AWAITING_ACTIVATION
        and mandate.mollie_mandate_id
    )


def _prepare_guest_activation(intent: RecurringCheckoutIntent) -> None:
    """Zet de herhaling van een gast inactief klaar tot de klik in de mail.

    Besluit B3: nooit ``request_mandate`` of ``start_mandate_for_schedule``, dus
    nooit een bestaande machtiging hergebruiken, nooit een actieve herhaling en
    geen uitnodigingsmail (``via_mandate`` slaat ook de aanmaakmail over). De
    termijn loopt vanaf het betaalmoment.

    De herhaling staat inactief zonder ``awaiting_confirmation``: het wachten zit op
    de intentie (``awaiting_activation``). ``awaiting_confirmation`` lezen klantbrede
    paden van de bestaande machtigingsflow (``_activeer_meewachtende_herhalingen``,
    ``withdraw_mandate_request``, ``expire_mandate_requests``); op het klantrecord van
    een ander zou de gast-herhaling daar meeliften op diens machtiging.
    """
    # audit: geen gebruikersactie - server-side betaaluitkomst; create_schedule logt de herhaling.
    schedule = create_schedule(
        tenant=intent.tenant,
        customer=intent.customer,
        template_order=intent.source_order,
        frequency=intent.frequency,
        weekday_mask=intent.weekday_mask,
        interval_days=intent.interval_days,
        start_date=_haalbare_start(intent),
        created_by_tenant=False,
        via_mandate=True,
        # COMMIT_57: de taal van de checkout, ook als de klik in de mail later komt.
        recorded_language=intent.source_order.language,
    )
    schedule.is_active = False
    schedule.save(update_fields=["is_active", "updated_at"])
    if schedule.template is not None:
        schedule.template.payment_method = PAYMENT_METHOD_DIRECT_DEBIT
        schedule.template.save(update_fields=["payment_method"])
    mark_awaiting_activation(intent, schedule, expires_at=_paid_moment(intent) + ACTIVATION_WINDOW)


def _paid_moment(intent: RecurringCheckoutIntent) -> datetime:
    """Wanneer de bronorder betaald werd; zonder tijdstip telt het moment van verwerken."""
    paid_at: datetime | None = (
        intent.source_order.payments.filter(status="paid", paid_at__isnull=False)
        .order_by("paid_at")
        .values_list("paid_at", flat=True)
        .first()
    )
    return paid_at or timezone.now()


def _validate_binding(intent: RecurringCheckoutIntent, order_id: int) -> None:
    order = intent.source_order
    if (
        order.pk != order_id
        or order.tenant_id != intent.tenant_id
        or order.customer_id != intent.customer_id
        or intent.customer.tenant_id != intent.tenant_id
    ):
        raise CheckoutIntentValidationError("Checkoutintentie hoort niet bij deze bronorder.")


def _order_is_settled(intent: RecurringCheckoutIntent) -> bool:
    order = intent.source_order
    if order.status not in _SETTLED_ORDER_STATUSES:
        return False
    if accepted_without_provider_settle(order):
        return True
    return order.payments.filter(status="paid").exists()


def accepted_without_provider_settle(order: Any) -> bool:
    """Of deze afgehandelde order geen toekomstige providerwebhook krijgt."""
    return bool(
        order.payment_method in _ACCEPTED_WITHOUT_PAYMENT
        or order.tenant.is_demo
        or (order.total is not None and order.total <= 0)
    )


def _matching_existing_schedule(intent: RecurringCheckoutIntent) -> OrderSchedule | None:
    schedule: OrderSchedule | None = (
        OrderSchedule.objects.for_tenant(intent.tenant)
        .select_related("template")
        .filter(customer_id=intent.customer_id, template_order_id=intent.source_order_id)
        .filter(Q(is_active=True) | Q(awaiting_confirmation=True))
        .first()
    )
    if schedule is None:
        return None
    if (
        schedule.frequency != intent.frequency
        or schedule.weekday_mask != intent.weekday_mask
        or schedule.interval_days != intent.interval_days
        or schedule.start_date not in (intent.start_date, _effective_start_date(intent))
    ):
        raise CheckoutIntentValidationError("Bestaande herhaling wijkt af van de checkoutintentie.")
    gekozen = _intent_betaalwijze(intent)
    if gekozen and (schedule.template is None or schedule.template.payment_method != gekozen):
        raise CheckoutIntentValidationError("Bestaande herhaling heeft een andere betaalwijze.")
    return schedule


def _effective_start_date(intent: RecurringCheckoutIntent) -> date:
    """De startdatum voor de schedule: de gekozen datum, of de eerste passende dag erna.

    Een intentie activeert pas als de betaling settlet (Mollie-webhook, late
    incasso-bevestiging). Ligt de gekozen startdatum dan al achter ons, dan schuift hij
    stil door naar de eerste dag van het ritme strikt na vandaag (optie A, productowner 3 sep
    2026: geen mail, de klant ziet de herhaling in zijn account). De intentie zelf houdt
    de oorspronkelijke datum; alleen de schedule krijgt de doorgeschoven datum
    (BTR-2026-0010: voorheen weigerden model-clean en create_schedule de verstreken
    datum en bleef de betaalde intentie stil op pending staan).
    """
    # audit: geen gebruikersactie - server-side betaaluitkomst; structured log hieronder
    today = timezone.localdate()
    if intent.start_date >= today:
        return intent.start_date
    shifted = first_run_after(
        frequency=intent.frequency,
        weekday_mask=list(intent.weekday_mask),
        interval_days=intent.interval_days,
        from_date=intent.start_date,
        until_date=today,
    )
    logger.info(
        "checkout_intent_start_shifted",
        intent_id=intent.pk,
        chosen_start_date=intent.start_date.isoformat(),
        effective_start_date=shifted.isoformat(),
    )
    return shifted


class GeenHaalbareStartError(Exception):
    """Er is binnen het ritme geen enkele dag waarop de vaste bestelling kan beginnen."""


def _haalbare_start(intent: RecurringCheckoutIntent) -> date:
    """De effectieve startdatum, op een dag die echt kan (koude blik 5 okt).

    Schuift een late betaling de start door naar een dag waarop het afhaalpunt dicht is
    of een product niet te krijgen is, dan de volgende ritmedag die wel kan: de betaalde
    wens gaat nooit stil verloren (zelfde klasse als BTR-2026-0010). Kan er geen enkele
    dag meer (product uit, winkel dicht), dan `GeenHaalbareStartError`.
    """
    from recurring_orders.services.eerste_dag import vind_haalbare_ritmedag

    dag = vind_haalbare_ritmedag(
        intent.source_order,
        _effective_start_date(intent),
        intent.frequency,
        list(intent.weekday_mask),
        intent.interval_days,
    )
    if dag is None:
        raise GeenHaalbareStartError(f"Geen dag waarop intentie {intent.pk} kan beginnen.")
    return dag


def _wijs_af_zonder_haalbare_start(intent: RecurringCheckoutIntent, *, reden: str = "") -> None:
    """De vaste bestelling kan niet starten: de wens afwijzen en de bakker het laten weten.

    Keuze van de productowner 5 okt (1a). Zonder `reden`: geen enkele dag kan meer; dan trekt hij bij
    incasso ook de machtiging van deze checkout in. Met `reden` (een andere weigering bij het
    aanmaken, mogelijk tijdelijk): niet intrekken, de reden gaat in de mail. De betaalde
    bestelling zelf gaat gewoon door; de bakker belt de klant. Eén mail per wens
    (idempotency op het intentie-id). Zonder meldadres van de bakkerij alleen een log.
    """
    # audit: geen gebruikersactie - server-side betaaluitkomst; reject_checkout_intent logt
    from notifications.email_queue.enqueue import enqueue

    reject_checkout_intent(intent)
    logger.warning("checkout_intent_geen_haalbare_start", intent_id=intent.pk, reden=reden)
    if intent.payment_method == PAYMENT_METHOD_DIRECT_DEBIT and not reden:
        # De eerste betaling maakte de machtiging al geldig; zonder vaste bestelling
        # trekken we hem in (na commit: Mollie-call buiten de lock), tenzij er iets op leunt.
        intent_pk = intent.pk
        transaction.on_commit(lambda: _trek_machtiging_in(intent_pk))
    ontvanger = (intent.tenant.notification_email or "").strip()
    if not ontvanger:
        logger.warning("start_mislukt_bakker_geen_meldadres", intent_id=intent.pk)
        return
    tenant, intent_id = intent.tenant, intent.pk
    sleutel = f"start-mislukt-bakker:{intent_id}"

    def _na_commit() -> None:
        from notifications.services.communication_context import context_voor_queue

        # Gedeelde mailbox van de bakkerij: tenantstandaard (COMMIT_78C004).
        enqueue(
            tenant_id=tenant.pk,
            mail_type="recurring_start_mislukt_bakker",
            recipient=ontvanger,
            context_ids={"intent_id": intent_id, "reden": reden},
            idempotency_key=sleutel,
            communication_context=context_voor_queue(
                tenant=tenant, event_key=sleutel, recipient=ontvanger
            ),
        )

    transaction.on_commit(_na_commit)


def _trek_machtiging_in(intent_id: int) -> None:
    """Na commit: de checkout-machtiging van een afgewezen wens intrekken; nooit een fout."""
    # audit: geen gebruikersactie - server-side opruimstap; _mark_revoked logt de machtiging
    from payments.services_direct_debit_revoke import (
        mandate_for_intent,
        revoke_checkout_mandate_zonder_herhaling,
    )

    try:
        # tenant-unscoped: interne on_commit-callback krijgt intent.pk van de reeds gevalideerde checkout-intentie.
        intent = RecurringCheckoutIntent.objects.select_related("tenant").get(pk=intent_id)
        mandate = mandate_for_intent(intent)
        if mandate is not None:
            uitkomst = revoke_checkout_mandate_zonder_herhaling(
                mandate, reason="Vaste bestelling uit de checkout kon niet starten."
            )
            logger.info("checkout_mandate_revoke", intent_id=intent_id, uitkomst=uitkomst)
    except Exception:
        logger.exception("checkout_mandate_revoke_error", intent_id=intent_id)


def _create_schedule_from_intent(intent: RecurringCheckoutIntent) -> OrderSchedule:
    values: dict[str, Any] = {
        "tenant": intent.tenant,
        "customer": intent.customer,
        "template_order": intent.source_order,
        "frequency": intent.frequency,
        "weekday_mask": intent.weekday_mask,
        "interval_days": intent.interval_days,
        "start_date": _haalbare_start(intent),
        "created_by_tenant": False,
        # COMMIT_57: de taal van de onveranderlijke checkout (bronorder), nooit opnieuw
        # op vrijgave getoetst; een dubbele callback hergebruikt de bestaande schedule.
        "recorded_language": intent.source_order.language,
    }
    if intent.payment_method == PAYMENT_METHOD_DIRECT_DEBIT:
        schedule, mandate = request_mandate(**values)
        from payments.services_direct_debit_checkout import is_checkout_first_payment

        van_deze_checkout = (
            mandate.first_payment is not None
            and mandate.first_payment.order_id == intent.source_order_id
            and is_checkout_first_payment(mandate.first_payment)
        )
        if van_deze_checkout and mandate.status == mandate.STATUS_VALID and schedule.is_active:
            # Pas nu loopt de vaste bestelling echt: dan pas "betaalt voortaan automatisch"
            # aan de bakker (de webhook van de eerste betaling meldt dit niet meer).
            from recurring_orders.services.mandate import notify_tenant_mandate_confirmed

            notify_tenant_mandate_confirmed(mandate)
        return schedule

    schedule = create_schedule(**values)
    gekozen = _intent_betaalwijze(intent)
    if gekozen and schedule.template is not None:
        schedule.template.payment_method = gekozen
        schedule.template.save(update_fields=["payment_method"])
        from recurring_orders.services.create import kenmerk_na_betaalwijze

        kenmerk_na_betaalwijze(schedule)
    return schedule


def _intent_betaalwijze(intent: RecurringCheckoutIntent) -> str:
    """De betaalwijze die de afspraak uit deze checkout krijgt; leeg als er geen keuze is.

    De checkout is altijd een klant die zelf start: elke keuze behalve incasso wordt
    op rekening (``betaalwijze_afspraak.betaalwijze_voor_afspraak``, besluit productowner 19 nov 2026, 1a).
    """
    if not intent.payment_method:
        return ""
    from recurring_orders.services.betaalwijze_afspraak import betaalwijze_voor_afspraak

    return betaalwijze_voor_afspraak(intent.payment_method, door_bakker=False, tenant=intent.tenant)
