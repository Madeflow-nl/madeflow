"""Lokale reservering en providerstatus voor POS-betalingen."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import models, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from mollie.api.error import ResponseError

from core.logging import get_logger
from payments.models import LIVE_PAYMENT_INTENT_Q, MollieTerminal, Payment, PinAttemptEvent
from payments.payment_intent import (
    PaymentIntentConflict,
    PaymentIntentReservation,
    mark_payment_intent_ambiguous,
    mark_payment_intent_rejected,
    mark_payment_intent_submitted,
    reserve_payment_intent,
)
from payments.pin_attempt import DEAD, DEAD_STATUS_BY_VERDICT, pin_attempt_state
from payments.pin_attempt_log import (
    SOURCE_START,
    SOURCE_WEBHOOK,
    record_pin_event,
    record_pin_transition,
)

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import Order
    from payments.terminal_providers import TerminalProvider

logger = get_logger(__name__)

POS_METHOD = "pointofsale"

# Mollie bewaart een Idempotency-Key één uur (docs.mollie.com/reference/api-idempotency):
# binnen dat uur geeft dezelfde key het oorspronkelijke antwoord terug (header
# Idempotent-Replayed), met een afwijkende body een 400, en daarna is het een nieuwe
# aanvraag. Dit is Mollie's venster, geen eigen kassatimer (besluit 3 sep 2026).
MOLLIE_IDEMPOTENCY_WINDOW = timedelta(hours=1)

# Mollie POS-betalingen verlopen ~15 min na aanmaken (gemeten 21 aug 2026); met wat
# marge geldt alleen een recentere poging als mogelijk nog levend op de terminal.
# Ouder = bij Mollie sowieso verlopen en dus niet meer blokkerend. Eén getal voor
# `terminal_busy` hieronder en `_open_pos_payment_on_terminal` in services_terminal.py.
POS_OPEN_WINDOW = timedelta(minutes=20)

# Mollie herhaalt een webhook die niet aankomt ongeveer een etmaal. Alleen een POS-intentie
# zonder provider-id uit die periode kan nog een late webhook krijgen (M-06).
POS_LATE_WEBHOOK_WINDOW = timedelta(days=2)

# Mollie-eindstatussen waarna een POS-opdracht nooit meer op het scherm komt, met de
# lokale status die erbij hoort (MOLLIE_STATUS_MAP in payments/services.py zegt hetzelfde).
_MOLLIE_DEAD_STATUS_MAP = {"expired": "expired", "canceled": "cancelled", "failed": "failed"}


class PosIntentConflict(PaymentIntentConflict):
    """De order, sleutel of terminal botst met een levende POS-intentie."""


class PosTerminalBusy(PosIntentConflict):
    """Een andere levende intentie heeft deze terminal al gereserveerd."""


def reserve_pos_intent(
    *,
    tenant: Tenant,
    order: Order,
    terminal: MollieTerminal,
    amount: Decimal,
    idempotency_key: str,
) -> PaymentIntentReservation:
    """Reserveer kort onder het terminalslot; de providercall volgt erbuiten."""
    with transaction.atomic():
        locked_terminal = (
            MollieTerminal.objects.select_for_update().filter(pk=terminal.pk, tenant=tenant).first()
        )
        if locked_terminal is None:
            raise PosIntentConflict("Deze terminal hoort niet bij deze bakkerij.")
        try:
            reservation = reserve_payment_intent(
                tenant=tenant,
                order=order,
                amount=amount,
                method=POS_METHOD,
                idempotency_key=idempotency_key,
            )
        except PaymentIntentConflict as exc:
            raise PosIntentConflict(str(exc)) from exc

        payment = reservation.payment
        terminal_id = str(locked_terminal.mollie_terminal_id)
        if reservation.created:
            record_pin_transition(payment, before=None, source=SOURCE_START)
        if not reservation.created:
            if payment.provider_creation_status == Payment.PROVIDER_CREATION_SUBMITTED and (
                payment.mollie_payment_id or payment.pos_reference
            ):
                return reservation
            if payment.metadata.get("terminal_id") != terminal_id:
                raise PosIntentConflict("De providersleutel hoort bij een andere terminal.")
            return reservation

        # Dezelfde definitie van "levend" als de orderconstraint (LIVE_PAYMENT_INTENT_Q:
        # pending, intentie gevuld, niet opzijgezet), plus het POS-tijdvenster dat een
        # constraint niet kan zien. Een afgewezen intentie staat op `failed` en valt
        # daardoor al buiten `pending`.
        terminal_busy = (
            Payment.objects.filter(
                LIVE_PAYMENT_INTENT_Q,
                order__tenant=tenant,
                method=POS_METHOD,
                metadata__terminal_id=terminal_id,
                created_at__gte=timezone.now() - POS_OPEN_WINDOW,
            )
            .exclude(pk=payment.pk)
            .exists()
        )
        if terminal_busy:
            mark_payment_intent_rejected(payment)
            # Geen logboekregel: de fout hieronder rolt de hele reservering terug, dus er
            # blijft geen poging over om iets over vast te leggen.
            raise PosTerminalBusy("De pinautomaat heeft al een levende betaalintentie.")

        payment.metadata = {"terminal_id": terminal_id}
        payment.save(update_fields=["metadata", "updated_at"])
        return reservation


def build_pos_create_body(
    *,
    order: Order,
    terminal_id: str,
    charge: Decimal,
    webhook_url: str,
    payment: Payment,
    key: str,
) -> dict[str, Any]:
    """Bouw de Mollie-create-body voor een POS-betaling; één bron voor eerste call en replay.

    Mollie geeft 400 zodra dezelfde Idempotency-Key met een afwijkende body terugkomt,
    dus een replay moet byte-gelijk zijn aan de eerste call. Puur: geen queries, geen
    klok.
    """
    return {
        "amount": {"currency": "EUR", "value": f"{charge:.2f}"},
        "method": POS_METHOD,
        "terminalId": terminal_id,
        "description": f"Bestelling {order.order_number}",
        "webhookUrl": webhook_url,
        "metadata": {
            "order_number": order.order_number,
            "idempotency_key": key,
            "payment_intent_id": payment.pk,
            "payment_intent_key": key,
        },
    }


def mollie_payment_expired(mollie_payment: Any) -> bool:
    """True als de Mollie-betaling z'n vervaltijd (``expiresAt``) al voorbij is.

    Een 'open' opdracht voorbij z'n vervaltijd is een zombie: de terminal pikte 'm
    nooit op en Mollie ruimt 'm soms niet netjes op. Zulke dode opdrachten mogen een
    nieuwe pin NIET blokkeren. Ontbrekende/onleesbare vervaltijd -> ``False`` (behandel
    als nog geldig; fail-closed tegen stapelen, de 20-min-window begrenst zombies al).
    """
    raw = getattr(mollie_payment, "expires_at", None)
    if not isinstance(raw, str):
        return False
    try:
        expires = parse_datetime(raw)
        return expires is not None and expires <= timezone.now()
    except (ValueError, TypeError):
        return False


def recover_ambiguous_pos_intents(
    provider: TerminalProvider,
    session: Any,
    *,
    tenant: Tenant,
    order: Order,
    terminal: MollieTerminal,
    charge: Decimal,
    webhook_url: str,
) -> Payment | None:
    """Ruim ambigue POS-intenties zonder providerid op vóór een nieuwe reservering.

    Een intentie die na een transportfout op ``ambiguous`` bleef staan heeft geen
    providerid en dus geen webhook, geen poll en geen vervaltijd die hem ooit opruimt;
    zonder dit pad houdt hij order en terminal voor altijd vast (BTR-2026-0006).
    Mollie's antwoord en Mollie's vensters zijn leidend, er loopt geen eigen timer.

    Waarheids-contract (fail-closed, tenant-isolatie):
    - Ouder dan ``MOLLIE_IDEMPOTENCY_WINDOW``: Mollie kent de key niet meer en een
      eventueel aangemaakte opdracht is na vijftien minuten vervallen -> ``rejected``.
    - Zelfde order, zelfde terminal, zelfde bedrag, binnen het uur: replay van
      ``payments.create`` met de opgeslagen key en dezelfde body. Mollie geeft de eerder
      aangemaakte betaling terug of maakt hem nu één keer aan. Staat die bij Mollie nog
      open (of is hij al betaald), dan wordt de intentie ``submitted`` en is hij de
      lopende pinbetaling (return-waarde). Is hij bij Mollie al verlopen, geannuleerd of
      mislukt, dan krijgt de intentie die eindstatus en start de aanroeper een verse
      poging (``None``).
    - Zelfde order, maar de kassier koos intussen een andere terminal of het bedrag
      veranderde: géén replay (de body moet byte-gelijk, en de pin zou op de oude
      terminal of voor het oude bedrag verschijnen) maar opzijzetten.
    - Andere order op dezelfde terminal, binnen het uur: géén replay (dat kan de pin
      van de oude order op het scherm zetten) maar opzijzetten; ``terminal_busy``
      negeert hem dan en ``adopt_lost_pos_response`` koppelt een late webhook alsnog.
    - Faalt de replay: ``record_pos_creation_error`` (transportfout blijft
      ``ambiguous``, een definitieve 4xx wordt ``rejected``) en de ``MollieError``
      bubbelt door; de aanroeper geeft de kassier dezelfde nette fout als bij een
      eerste poging.
    - Alleen intenties met ``intent_tenant_id=tenant.pk`` en een order van deze tenant.
    """
    # audit: geen gebruikersactie - providerherstel; de kassier ziet alleen de uitkomst
    terminal_id = str(terminal.mollie_terminal_id)
    now = timezone.now()
    candidates = (
        Payment.objects.filter(
            LIVE_PAYMENT_INTENT_Q,
            intent_tenant_id=tenant.pk,
            order__tenant=tenant,
            method=POS_METHOD,
            provider_creation_status=Payment.PROVIDER_CREATION_AMBIGUOUS,
        )
        .filter(models.Q(order=order) | models.Q(metadata__terminal_id=terminal_id))
        .filter(models.Q(mollie_payment_id__isnull=True) | models.Q(mollie_payment_id=""))
        .filter(pos_reference="")
        .order_by("created_at")
    )
    from payments.terminal_providers import AMBIGUOUS_CHECK_LAST, ambiguous_policy

    if ambiguous_policy(provider) == AMBIGUOUS_CHECK_LAST:
        # Aanbieder zonder idempotentie (Pin Vandaag): eerst navragen, nooit blind herhalen
        # en niet op leeftijd afwijzen. Eigen module; het pad hieronder blijft ongewijzigd.
        from payments.services_pos_resolve import recover_by_last_transaction

        return recover_by_last_transaction(
            provider,
            session,
            tenant=tenant,
            order=order,
            terminal=terminal,
            charge=charge,
            webhook_url=webhook_url,
            candidates=candidates,
        )
    replayed: Payment | None = None
    for intent in candidates:
        age = now - intent.created_at
        if age > provider.idempotency_window:
            before = pin_attempt_state(intent)
            mark_payment_intent_rejected(intent)
            record_pin_transition(
                intent, before=before, source=SOURCE_START, detail={"reason": "key_expired"}
            )
            logger.info(
                "pos_intent_key_expired",
                payment_id=intent.pk,
                order_id=intent.order_id,
                age_seconds=int(age.total_seconds()),
            )
            continue
        intent_terminal_id = str(intent.metadata.get("terminal_id") or terminal_id)
        if intent.order_id == order.pk:
            if intent_terminal_id != terminal_id:
                reason = "terminal_changed"
            elif intent.amount != charge:
                reason = "amount_changed"
            else:
                replayed = _replay_pos_intent(
                    provider,
                    session,
                    intent=intent,
                    order=order,
                    terminal=terminal,
                    webhook_url=webhook_url,
                    age=age,
                )
                continue
        else:
            reason = "other_order_on_terminal"
        opzij = Payment.objects.filter(pk=intent.pk, pos_set_aside_at__isnull=True).update(
            pos_set_aside_at=now
        )
        if opzij:
            record_pin_event(
                intent,
                kind=PinAttemptEvent.KIND_SET_ASIDE,
                source=SOURCE_START,
                from_state=pin_attempt_state(intent),
                detail={"reason": reason},
            )
        logger.info(
            "pos_intent_set_aside",
            payment_id=intent.pk,
            order_id=intent.order_id,
            blocked_order_id=order.pk,
            terminal_id=terminal_id,
            reason=reason,
        )
    return replayed


def _replay_pos_intent(
    provider: TerminalProvider,
    session: Any,
    *,
    intent: Payment,
    order: Order,
    terminal: MollieTerminal,
    webhook_url: str,
    age: timedelta,
) -> Payment | None:
    from payments.terminal_providers import TerminalSubmitError

    key = str(intent.idempotency_key)
    try:
        submission = provider.submit(
            session,
            order=order,
            terminal=terminal,
            payment=intent,
            charge=intent.amount,
            webhook_url=webhook_url,
            key=key,
        )
    except TerminalSubmitError as exc:
        record_pos_creation_error(intent, definitive=exc.definitive)
        logger.error(
            "pos_intent_replay_failed",
            payment_id=intent.pk,
            order_id=order.pk,
            creation_status=intent.provider_creation_status,
            error=str(exc),
        )
        raise
    stored = store_pos_submission(
        intent,
        submission.provider_id,
        field=provider.reference_field,
        provider_key=provider.key,
    )
    # Dood alleen op positief bewijs van de aanbieder; een onbekende status telt als levend
    # (fail-closed tegen een tweede opdracht op het scherm).
    dead = submission.verdict in DEAD
    # De Mollie-client toont de header Idempotent-Replayed niet aan de aanroeper (alleen
    # een logging.warning), dus hier zonder die vlag; de leeftijd zegt genoeg.
    logger.info(
        "pos_intent_replayed",
        payment_id=stored.pk,
        order_id=order.pk,
        mollie_id=submission.provider_id,
        mollie_status=submission.provider_status,
        age_seconds=int(age.total_seconds()),
        dead=dead,
    )
    if not dead:
        return stored
    # De aanbieder gaf de oorspronkelijke opdracht terug, maar die is intussen verlopen,
    # geannuleerd of mislukt (een Mollie-POS-opdracht leeft 15 minuten): het kenmerk ligt
    # vast, de intentie krijgt de eindstatus van de aanbieder en de aanroeper start vers.
    before = pin_attempt_state(stored)
    dead_status = DEAD_STATUS_BY_VERDICT[submission.verdict]
    if Payment.objects.filter(pk=stored.pk, status="pending").update(status=dead_status):
        stored.status = dead_status
        record_pin_transition(
            stored,
            before=before,
            source=SOURCE_START,
            verdict=submission.verdict,
            detail={"provider_status": submission.provider_status, "reason": "replay_dead"},
        )
    return None


def pos_attempt_unresolved(tenant: Tenant, idempotency_key: str) -> bool:
    """Leeft de pinpoging met deze sleutel nog zonder dat de aanbieder antwoordde?

    Dan moet de kassa bij "Opnieuw" dezelfde sleutel sturen: de betaling kan bij de
    aanbieder bestaan, en alleen dezelfde sleutel herneemt hem. Alleen lezen, tenant-gescoopt.
    """
    return Payment.objects.filter(
        intent_tenant_id=tenant.pk,
        order__tenant=tenant,
        method=POS_METHOD,
        idempotency_key=str(idempotency_key),
        status="pending",
        provider_creation_status__in=(
            Payment.PROVIDER_CREATION_RESERVED,
            Payment.PROVIDER_CREATION_AMBIGUOUS,
        ),
    ).exists()


def record_pos_creation_error(payment: Payment, *, definitive: bool) -> None:
    """Bewaar een providerfout zonder een onzekere poging opnieuw te openen.

    ``definitive`` komt van de stekker van de aanbieder (ADR-0020, regel 3): alleen een
    bewezen afwijzing opent de bestelling voor een nieuwe sleutel.
    """
    before = pin_attempt_state(payment)
    if definitive:
        mark_payment_intent_rejected(payment)
    else:
        mark_payment_intent_ambiguous(payment)
    record_pin_transition(
        payment,
        before=before,
        source=SOURCE_START,
        detail={"reason": "rejected" if definitive else "no_answer"},
    )


def store_pos_submission(
    payment: Payment,
    provider_id: str,
    *,
    field: str = "mollie_payment_id",
    provider_key: str = "",
) -> Payment:
    """Leg provider-id en acceptatie samen atomair vast.

    ``field`` is de kolom van de aanbieder (``TerminalProvider.reference_field``). Is dat
    het neutrale kenmerk, dan gaat de aanbieder (``provider_key``) in dezelfde
    schrijfactie mee: een kenmerk zonder aanbieder is van niemand.

    Raises:
        PosIntentConflict: een tweede id of een tweede aanbieder voor dezelfde poging, of
            een neutraal kenmerk zonder aanbieder.
    """
    neutral = field == Payment.POS_REFERENCE_FIELD
    if neutral and not provider_key:
        raise PosIntentConflict("Een neutraal kenmerk heeft een aanbieder nodig.")
    with transaction.atomic():
        stored = Payment.objects.select_for_update().get(pk=payment.pk)
        current = getattr(stored, field)
        if current and current != provider_id:
            raise PosIntentConflict("De provider gaf twee ids voor dezelfde POS-poging.")
        update_fields = [field, "updated_at"]
        if neutral:
            if stored.pos_provider and stored.pos_provider != provider_key:
                raise PosIntentConflict("Twee aanbieders voor dezelfde POS-poging.")
            stored.pos_provider = provider_key
            update_fields.append("pos_provider")
        before = pin_attempt_state(stored)
        setattr(stored, field, provider_id)
        stored.save(update_fields=update_fields)
        mark_payment_intent_submitted(stored)
        record_pin_transition(stored, before=before, source=SOURCE_START)
    return stored


def has_recent_lost_pos_intent(tenant: Tenant) -> bool:
    """Of deze tenant een POS-intentie heeft die nog op een late webhook kan wachten.

    Zelfde selectie als ``adopt_lost_pos_response`` (nog geen provider-id), beperkt tot
    ``POS_LATE_WEBHOOK_WINDOW``. Zonder zo'n intentie vraagt de webhook een onbekend id
    niet bij Mollie na: anders kost elke anonieme aanvraag een Mollie-call (M-06).
    """
    return (
        Payment.objects.filter(
            models.Q(mollie_payment_id__isnull=True) | models.Q(mollie_payment_id=""),
            intent_tenant_id=tenant.pk,
            order__tenant=tenant,
            method=POS_METHOD,
            created_at__gte=timezone.now() - POS_LATE_WEBHOOK_WINDOW,
        )
        .exclude(provider_creation_status="")
        .exists()
    )


def adopt_lost_pos_response(tenant: Tenant, mollie_payment: Any) -> Payment | None:
    """Koppel een late webhook alleen aan een POS-intentie van dezelfde tenant."""
    metadata = getattr(mollie_payment, "metadata", None)
    if not isinstance(metadata, dict):
        return None
    intent_id = metadata.get("payment_intent_id")
    intent_key = str(metadata.get("payment_intent_key") or "")
    provider_id = str(getattr(mollie_payment, "id", "") or "")
    if not intent_id or not intent_key or not provider_id:
        return None

    with transaction.atomic():
        payment = (
            Payment.objects.select_for_update()
            .filter(
                pk=intent_id,
                intent_tenant_id=tenant.pk,
                order__tenant=tenant,
                method=POS_METHOD,
                idempotency_key=intent_key,
            )
            .exclude(provider_creation_status="")
            .first()
        )
        if payment is None:
            return None
        if payment.mollie_payment_id and payment.mollie_payment_id != provider_id:
            return None
        before = pin_attempt_state(payment)
        payment.mollie_payment_id = provider_id
        payment.provider_creation_status = Payment.PROVIDER_CREATION_SUBMITTED
        update_fields = ["mollie_payment_id", "provider_creation_status", "updated_at"]
        if payment.status == "failed":
            # Lokaal afgewezen (verlopen key, BTR-2026-0006) maar Mollie bewijst met deze
            # webhook dat de betaling wél bestaat. Terug naar pending zodat
            # process_webhook de providerstatus kan landen (eindstatussen negeert hij),
            # en opzij zodat hij geen nieuwe pin op dezelfde order blokkeert.
            payment.status = "pending"
            payment.pos_set_aside_at = payment.pos_set_aside_at or timezone.now()
            update_fields += ["status", "pos_set_aside_at"]
        payment.save(update_fields=update_fields)
        record_pin_transition(
            payment, before=before, source=SOURCE_WEBHOOK, detail={"reason": "late_webhook"}
        )
    return payment


def _is_definitive_provider_rejection(exc: Exception) -> bool:
    if not isinstance(exc, ResponseError):
        return False
    status_value = getattr(exc, "status", None)
    if not isinstance(status_value, int | str):
        return False
    try:
        status = int(status_value)
    except ValueError:
        return False
    return 400 <= status < 500 and status not in (408, 409, 425, 429)
