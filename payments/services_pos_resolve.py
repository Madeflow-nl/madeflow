"""Onzekere pinpoging ophelderen bij een aanbieder zonder idempotentie (PV_5b, ADR-0020).

Pin Vandaag weigert een dubbele eigen referentie niet en kan niet zoeken op onze referentie.
Een onzekere start mag dus niet blind herhaald worden met dezelfde sleutel (dat kan een
tweede betaling op de terminal zetten) en ook niet op leeftijd worden afgewezen (de klant
kan nog betalen). Wel geeft de aanbieder de laatste transactie op de terminal.

Niet blokkeren: een kassier in een drukke winkel wacht niet, en een terminal neemt maar één
betaling tegelijk. Daarom vóór elke nieuwe start op deze terminal één keer opvragen:

- staat de onzekere opdracht daar (onze sleutel): adopteren; een einduitspraak landt meteen;
- staat hij er niet en is het dezelfde bestelling, terminal en bedrag: veilig opnieuw starten
  met dezelfde sleutel (bezet = de terminal is toch bezig: de poging blijft onzeker);
- anders: opzijzetten zoals bij Mollie en CCV; de opruimtaak volgt hem.

Alleen aangeroepen vanuit ``recover_ambiguous_pos_intents`` voor een stekker met
``ambiguous_policy == AMBIGUOUS_CHECK_LAST``; het pad van Mollie en CCV raakt dit niet.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal
from typing import TYPE_CHECKING, Any, cast

from django.utils import timezone

from core.logging import get_logger
from payments.models import Payment, PinAttemptEvent
from payments.payment_landing import land_pos_verdict
from payments.pin_attempt import DEAD, MONEY_COMMITTED, pin_attempt_state
from payments.pin_attempt_log import SOURCE_START, record_pin_event
from payments.services_terminal_intent import record_pos_creation_error, store_pos_submission
from payments.terminal_providers import TerminalSubmitError

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import Order
    from payments.models import MollieTerminal
    from payments.terminal_providers import AmbiguityResolver, TerminalProvider

logger = get_logger(__name__)


class TerminalCheckFailed(TerminalSubmitError):
    """De laatste transactie op de terminal was niet te lezen; er start niets nieuws.

    Onzeker (``definitive=False``): de onzekere poging blijft zoals hij was.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message, definitive=False)


def recover_by_last_transaction(
    provider: TerminalProvider,
    session: Any,
    *,
    tenant: Tenant,
    order: Order,
    terminal: MollieTerminal,
    charge: Decimal,
    webhook_url: str,
    candidates: Iterable[Payment],
) -> Payment | None:
    """Helder de onzekere pogingen op deze terminal op; geef de pin van deze bestelling terug.

    ``None``: er loopt (nu) geen pin voor deze bestelling; de aanroeper start vers.

    Raises:
        TerminalCheckFailed: de aanbieder gaf geen bruikbaar antwoord op de vraag naar de
            laatste transactie. Niets is veranderd.
        TerminalSubmitError: het opnieuw starten werd niet aangenomen.
    """
    resolver = cast("AmbiguityResolver", provider)
    terminal_id = str(terminal.mollie_terminal_id)
    result: Payment | None = None
    for intent in candidates:
        intent_terminal_id = str(intent.metadata.get("terminal_id") or terminal_id)
        if intent_terminal_id != terminal_id:
            # Deze terminal zegt niets over een andere: opzij, de opruimtaak volgt hem.
            _set_aside(intent, order=order, terminal_id=terminal_id, reason="terminal_changed")
            continue
        try:
            resolution = resolver.resolve_ambiguous(session, intent=intent, terminal=terminal)
        except TerminalSubmitError as exc:
            logger.warning(
                "pos_intent_check_failed",
                payment_id=intent.pk,
                order_id=intent.order_id,
                terminal_id=terminal_id,
            )
            raise TerminalCheckFailed(str(exc)) from exc

        same_order = intent.order_id == order.pk
        if resolution.found:
            stored = store_pos_submission(
                intent,
                resolution.provider_id,
                field=provider.reference_field,
                provider_key=provider.key,
            )
            if resolution.verdict in MONEY_COMMITTED or resolution.verdict in DEAD:
                land_pos_verdict(
                    stored,
                    resolution.verdict,
                    source=SOURCE_START,
                    detail={"reason": "adopted_from_terminal"},
                )
                stored.refresh_from_db()
            logger.info(
                "pos_intent_adopted",
                payment_id=stored.pk,
                order_id=stored.order_id,
                provider_status=resolution.provider_status,
                verdict=str(resolution.verdict),
            )
            if same_order and resolution.verdict not in DEAD:
                result = stored
            continue

        if same_order and intent.amount == charge:
            result = _restart(
                provider,
                session,
                intent=intent,
                order=order,
                terminal=terminal,
                webhook_url=webhook_url,
            )
            continue
        reason = "amount_changed" if same_order else "other_order_on_terminal"
        _set_aside(intent, order=order, terminal_id=terminal_id, reason=reason)
    return result


def _restart(
    provider: TerminalProvider,
    session: Any,
    *,
    intent: Payment,
    order: Order,
    terminal: MollieTerminal,
    webhook_url: str,
) -> Payment:
    """Start opnieuw met dezelfde sleutel: de terminal toonde onze opdracht niet.

    Meldt de aanbieder "bezet", dan staat er toch iets op de terminal (misschien de onze,
    nog niet zichtbaar): de poging blijft onzeker en wordt niet afgewezen.
    """
    try:
        submission = provider.submit(
            session,
            order=order,
            terminal=terminal,
            payment=intent,
            charge=intent.amount,
            webhook_url=webhook_url,
            key=str(intent.idempotency_key),
        )
    except TerminalSubmitError as exc:
        record_pos_creation_error(intent, definitive=exc.definitive and not exc.busy)
        logger.error(
            "pos_intent_restart_failed",
            payment_id=intent.pk,
            order_id=order.pk,
            busy=exc.busy,
            definitive=exc.definitive,
        )
        raise
    stored = store_pos_submission(
        intent, submission.provider_id, field=provider.reference_field, provider_key=provider.key
    )
    logger.info("pos_intent_restarted", payment_id=stored.pk, order_id=order.pk)
    return stored


def _set_aside(intent: Payment, *, order: Order, terminal_id: str, reason: str) -> None:
    """Zet een onzekere poging opzij, net als het pad van Mollie en CCV (zelfde gebeurtenis)."""
    now = timezone.now()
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
