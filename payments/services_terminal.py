"""Mollie Terminals-API discovery (mollie-pinterminal COMMIT_3).

Haalt de terminals op het Mollie-account van de tenant op (``client.terminals.list()``)
en levert ze genormaliseerd. Eist de eigen Mollie-key via ``PaymentService`` (COMMIT_1,
fail-closed): een tenant valt NOOIT terug op de globale ``settings.MOLLIE_API_KEY``.
Maakt GEEN ``MollieTerminal``-rijen aan — koppelen gebeurt in COMMIT_4; discovery werkt
alleen ``last_status``/``last_seen_at`` bij op rijen die al bij deze tenant horen. Zie
``docs/features/mollie-pinterminal.md``.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone
from mollie.api.error import Error as MollieError

from core.logging import get_logger
from payments.models import MollieTerminal, Payment, PinAttemptEvent
from payments.pin_attempt import Verdict, pin_attempt_state
from payments.pin_attempt_log import (
    SOURCE_CLEANUP,
    PinTransitionRefused,
    record_pin_event,
    set_pin_attempt_status,
)
from payments.services import PaymentService
from payments.services_pos_resolve import TerminalCheckFailed
from payments.services_terminal_intent import POS_OPEN_WINDOW, mollie_payment_expired
from payments.terminal_providers import (
    AMBIGUOUS_CHECK_LAST,
    TerminalSubmitError,
    ambiguous_policy,
    provider_for_payment,
    provider_for_terminal,
)

if TYPE_CHECKING:
    from uuid import UUID

    from core.models import Tenant
    from kassa.models import KassaTrustedDevice
    from orders.models import Order

logger = get_logger(__name__)

# Mollie's Point-of-Sale-method; tevens de ``Payment.method``-waarde voor een
# pinterminal-betaling (zo herkent de openstaande-betaling-check 'm en telt C10
# 'm als pin-omzet via ``REVENUE_PAYMENT_METHODS``).
POS_METHOD = "pointofsale"


class TerminalDiscoveryError(Exception):
    """De Mollie Terminals-API gaf een fout; discovery faalt fail-closed.

    Bewust een eigen type zodat de koppel-view (COMMIT_4) één nette melding kan
    tonen en een API-fout NOOIT als lege "geen terminals, alles ok"-lijst leest.
    """


@dataclass(frozen=True)
class DiscoveredTerminal:
    """Eén bij Mollie ontdekte terminal, genormaliseerd (geen secrets)."""

    terminal_id: str
    label: str
    brand: str
    model: str
    status: str
    mode: str


def _iter_paginated(paginated: Any) -> Iterator[Any]:
    """Loop alle pagina's van een Mollie-lijst af (``has_next``/``get_next``)."""
    page = paginated
    while page is not None:
        yield from page
        page = page.get_next() if page.has_next() else None


def _mode_from_key(api_key: str) -> str:
    """Test/live volgt deterministisch uit het key-voorvoegsel.

    Een ``test_``-key ziet bij Mollie uitsluitend test-terminals, een ``live_``-key
    uitsluitend live; de key bepaalt de modus, niet een (ongedocumenteerd) terminal-veld.
    """
    return MollieTerminal.MODE_TEST if api_key.startswith("test_") else MollieTerminal.MODE_LIVE


def discover_terminals(tenant: Tenant) -> list[DiscoveredTerminal]:
    """Haal de Mollie-terminals van ``tenant`` op en lever ze genormaliseerd.

    Waarheids-contract (fail-closed, tenant-isolatie):
    - Eist de eigen Mollie-key via ``PaymentService`` (COMMIT_1): een tenant zónder
      eigen key krijgt ``ImproperlyConfigured`` — NOOIT de globale
      ``settings.MOLLIE_API_KEY`` (anders geld/acties op het verkeerde account).
    - Een Mollie-API-fout wordt ``TerminalDiscoveryError`` (nooit een lege lijst die
      als "geen terminals, alles ok" leest).
    - Maakt geen rijen aan; werkt alleen ``last_status``/``last_seen_at`` bij op
      ``MollieTerminal``-rijen die al bij deze tenant horen (``for_tenant``-gescoped).

    Raises:
        ImproperlyConfigured: tenant zonder eigen Mollie-key (via ``PaymentService``).
        TerminalDiscoveryError: de Mollie Terminals-API gaf een fout.
    """
    service = PaymentService(tenant)  # fail-closed key-eis (COMMIT_1); geen globale fallback
    mode = _mode_from_key(str(tenant.mollie_api_key))

    try:
        mollie_terminals = list(_iter_paginated(service.client.terminals.list()))
    except MollieError as exc:
        logger.warning("mollie_terminals_discovery_failed", tenant=tenant.pk, error=str(exc))
        raise TerminalDiscoveryError(
            "De Mollie-terminals konden niet worden opgehaald. Probeer het later opnieuw."
        ) from exc

    discovered: list[DiscoveredTerminal] = []
    now = timezone.now()
    # bewust lineair: per terminal normaliseren + (indien al gekoppeld) de lokale rij
    # bijwerken. Geen rij aanmaken — dat is COMMIT_4. Een bakkerij heeft een handvol
    # terminals, dus de per-rij-update is verwaarloosbaar.
    for term in mollie_terminals:
        terminal_id = str(getattr(term, "id", "") or "")
        if not terminal_id:
            continue
        status = str(getattr(term, "status", "") or "")
        discovered.append(
            DiscoveredTerminal(
                terminal_id=terminal_id,
                label=str(getattr(term, "description", "") or ""),
                brand=str(getattr(term, "brand", "") or ""),
                model=str(getattr(term, "model", "") or ""),
                status=status,
                mode=mode,
            )
        )
        MollieTerminal.objects.for_tenant(tenant).filter(
            provider=MollieTerminal.PROVIDER_MOLLIE, mollie_terminal_id=terminal_id
        ).update(last_status=status, last_seen_at=now)

    return discovered


class PosPaymentError(Exception):
    """Een POS-betaling kan niet worden gestart (fail-closed, niet-technische melding)."""


_POS_START_FAILED = "De pinterminal kon niet worden gestart. Probeer het opnieuw."
_POS_TERMINAL_BUSY = (
    "De pinautomaat is nog bezig met de vorige betaling. Druk die weg op het "
    "apparaat en probeer opnieuw."
)
# Bij een aanbieder zonder idempotentie (Pin Vandaag) weet de kassa na een onzekere start
# niet of het bedrag op de terminal staat. De kassier kan dat zien; "Opnieuw" vraagt eerst
# de terminal na en start nooit dubbel (docs/features/pinvandaag-pinterminal.md).
_POS_LOOK_AT_TERMINAL = (
    "Kijk op de pinautomaat. Staat het bedrag erop? Laat de klant pinnen. "
    "Staat er niets? Druk op Opnieuw."
)
_POS_TERMINAL_CHECK_FAILED = "Kon de pinautomaat niet controleren. Probeer het opnieuw."


def _start_error_message(provider: Any, exc: TerminalSubmitError) -> str:
    """De uitleg aan de kassier; voor Mollie en CCV ongewijzigd."""
    if exc.busy:
        return _POS_TERMINAL_BUSY
    if not exc.definitive and ambiguous_policy(provider) == AMBIGUOUS_CHECK_LAST:
        return _POS_LOOK_AT_TERMINAL
    return _POS_START_FAILED


def _open_pos_payment_on_terminal(
    service: PaymentService, tenant: Tenant, terminal: MollieTerminal, *, exclude_order: Order
) -> Any | None:
    """Geef een nog bij Mollie 'open' staande POS-betaling op deze terminal terug, of None.

    Deze grendel bestaat niet meer om een botsing te voorkomen: gemeten op 21 augustus
    2026 annuleert de terminal een tweede opdracht zelf binnen zeventien seconden, en er
    gingen 118 geslaagde pinbetalingen over hetzelfde apparaat terwijl er vijf opdrachten
    van 12 juli nog op 'open' stonden. Wat hij nog wél doet is de kassier vertellen wat er
    aan de hand is: staat het bedrag nog op het scherm, dan is een kale "betaling mislukt"
    onbruikbaar en de uitleg "druk de vorige weg op het apparaat" wel.

    Genegeerd worden daarom: een opdracht die de kassier opzij zette
    (``pos_set_aside_at``; hij wacht er niet meer op en de opdracht bereikte de terminal
    aantoonbaar nooit), en een 'open' opdracht voorbij z'n vervaltijd (zombie die Mollie
    niet netjes laat vervallen). Alleen betalingen van de laatste 20 min worden
    nagetrokken (ouder is bij Mollie al verlopen); een Mollie-leesfout blokkeert NIET
    (dat mag een legitieme verkoop niet tegenhouden). Scoping op ``details.terminalId``
    zodat een open betaling op een ANDERE terminal deze niet blokkeert.
    """
    recent = (
        Payment.objects.filter(
            order__tenant=tenant,
            method=POS_METHOD,
            status="pending",
            pos_set_aside_at__isnull=True,  # opzijgezet -> blokkeert niet meer
            created_at__gte=timezone.now() - POS_OPEN_WINDOW,
            mollie_payment_id__isnull=False,
        )
        .exclude(order=exclude_order)
        .exclude(mollie_payment_id="")
    )
    for pay in recent:
        mollie_id = pay.mollie_payment_id
        if not mollie_id:
            continue
        try:
            mollie_payment = service.client.payments.get(mollie_id)
        except MollieError:
            continue
        if str(getattr(mollie_payment, "status", "") or "") != "open":
            continue
        if mollie_payment_expired(mollie_payment):
            continue  # zombie voorbij z'n vervaltijd -> niet blokkeren
        details = getattr(mollie_payment, "details", None) or {}
        if details.get("terminalId") == terminal.mollie_terminal_id:
            return mollie_payment
    return None


def create_pos_payment(
    *,
    order: Order,
    device: KassaTrustedDevice,
    webhook_url: str,
    idempotency_key: UUID,
    amount: Decimal | None = None,
) -> Payment:
    """Start een Point-of-Sale-betaling op de door dit toestel gekozen terminal.

    ``amount`` is het te innen bedrag; ``None`` (default) = het volledige
    ``order.total`` (een nieuwe toonbankverkoop). Een afhaal-order die al (deels)
    online is voldaan en aan de balie wordt bijbetaald, geeft hier het OPENSTAAND
    SALDO mee, zodat de terminal niet per ongeluk het volledige totaal nogmaals int.
    Fail-closed: een bedrag ``<= 0`` weigert (nooit een lege pinbetaling starten).

    Waarheids-contract (fail-closed, tenant-isolatie, idempotent):
    - ``device.selected_terminal`` MOET gezet zijn (de kassier koos een terminal,
      COMMIT_6); leeg → ``PosPaymentError`` (nooit blind een terminal kiezen).
    - De terminal én het toestel horen bij ``order.tenant`` — anders
      ``PosPaymentError`` (geen cross-tenant-aansturing; vangnet naast de
      buitendeur-validatie van COMMIT_6).
    - Idempotent op ``idempotency_key``: een herhaalde call adopteert dezelfde
      ``Payment``. Na bewezen provideracceptatie volgt geen tweede call; na een
      ambigue transportfout wordt dezelfde providerkey opnieuw gebruikt.
    - Max één openstaande POS-``Payment`` per order: een tweede gelijktijdige
      pinpoging → ``PosPaymentError``. Een door de kassier opzijgezette poging telt
      hier niet mee, anders blijft die bestelling permanent onpinbaar.
    - Max één bij Mollie 'open' staande POS-betaling per TERMINAL: staat er al een
      open pinopdracht op dezelfde terminal (bv. de terminal stond uit bij de vorige
      poging), dan → ``PosPaymentError`` met de uitleg dat er nog iets op het apparaat
      staat. Ook hier telt een opzijgezette poging niet mee.
    - De lokale ``Payment`` ontstaat vóór de Mollie-call als gereserveerde intentie.
      Een timeout blijft ambigue en herneembaar met dezelfde sleutel; alleen een
      bewezen definitieve afwijzing opent de order voor een nieuwe sleutel.
    - Vereist de eigen Mollie-key via ``PaymentService`` (COMMIT_1): geen eigen
      key → ``ImproperlyConfigured`` vóór enige Mollie-call of record.

    Raises:
        PosPaymentError: een order met sats-korting zonder bitcoinbetaling,
            geen/ongeldige terminal, een bedrag <= 0, dubbele
            openstaande betaling, of een Mollie-API-fout bij het aanmaken.
        ImproperlyConfigured: tenant zonder eigen Mollie-key (via ``PaymentService``).
    """
    from promotions.services.policy import SatsOrderBitcoinOnly, refuse_non_bitcoin_payment

    # Sats-korting: alleen bitcoin (docs/features/actiecodes.md); vóór elke terminalcall.
    try:
        refuse_non_bitcoin_payment(order)
    except SatsOrderBitcoinOnly as exc:
        raise PosPaymentError(str(exc)) from exc

    tenant = order.tenant
    terminal = device.selected_terminal
    if terminal is None:
        raise PosPaymentError("Kies eerst een pinterminal op dit toestel.")
    if device.tenant_id != tenant.pk or terminal.tenant_id != tenant.pk:
        raise PosPaymentError("Deze terminal hoort niet bij deze bakkerij.")

    charge = order.total if amount is None else amount
    if charge is None or charge <= 0:
        raise PosPaymentError("Er staat geen bedrag open om af te rekenen.")

    # Idempotent: dezelfde sleutel op deze order → de bestaande betaling terug.
    # Op het eigen veld en niet op `metadata`: dat wordt door elke webhookverwerking
    # volledig overschreven (payments/services.py, process_webhook), en de pin-poll
    # triggert die elke twee seconden. Stond de sleutel alleen daar, dan was hij na
    # de eerste poll weg en strandde een tweede poging op de per-order-grendel.
    key = str(idempotency_key)
    existing = Payment.objects.filter(
        order=order,
        idempotency_key=key,
        provider_creation_status="",
    ).first()
    if existing is not None:
        return existing

    # Max één openstaande POS-betaling per order (tweede gelijktijdige poging weigeren).
    # Een opzijgezette poging telt niet mee: die heeft geen tijdvenster dat hem ooit laat
    # vervallen, waardoor een afhaalbestelling er anders permanent onpinbaar door blijft.
    if Payment.objects.filter(
        order=order,
        method=POS_METHOD,
        status="pending",
        pos_set_aside_at__isnull=True,
        provider_creation_status="",
    ).exists():
        raise PosPaymentError("Er loopt al een pinbetaling voor deze bestelling.")

    # Vanaf hier praat alleen de stekker van de aanbieder met de buitenwereld (ADR-0020).
    # De sessie opent vóór elk record en elke call: geen eigen sleutel = geen betaling.
    provider = provider_for_terminal(terminal)
    session = provider.open_session(tenant)

    # Voorkom stapelen: staat er op DEZE terminal nog een pinopdracht 'open' (bv. de
    # terminal stond uit toen de vorige poging startte), start er dan geen tweede
    # bovenop - die botsen op het apparaat en lopen vast tot de eerste vervalt.
    if provider.terminal_occupied(session, tenant=tenant, terminal=terminal, exclude_order=order):
        raise PosPaymentError(
            "De pinautomaat is nog bezig met de vorige betaling. Druk die weg op het "
            "apparaat en probeer opnieuw."
        )

    from payments.services_terminal_intent import (
        PosIntentConflict,
        PosTerminalBusy,
        record_pos_creation_error,
        recover_ambiguous_pos_intents,
        reserve_pos_intent,
        store_pos_submission,
    )

    # Ambigue intentie zonder providerid eerst via de aanbieder oplossen (replay op dezelfde
    # order, opzij op een andere, afgewezen na het sleutelvenster); een replay ís de pin.
    try:
        replayed = recover_ambiguous_pos_intents(
            provider,
            session,
            tenant=tenant,
            order=order,
            terminal=terminal,
            charge=charge,
            webhook_url=webhook_url,
        )
    except TerminalCheckFailed as exc:
        logger.error("pos_terminal_check_failed", order_number=order.order_number)
        raise PosPaymentError(_POS_TERMINAL_CHECK_FAILED) from exc
    except TerminalSubmitError as exc:
        logger.error("mollie_pos_payment_failed", order_number=order.order_number, error=str(exc))
        if ambiguous_policy(provider) == AMBIGUOUS_CHECK_LAST:
            raise PosPaymentError(_start_error_message(provider, exc)) from exc
        raise PosPaymentError(_POS_START_FAILED) from exc
    if replayed is not None:
        return replayed

    try:
        reservation = reserve_pos_intent(
            tenant=tenant,
            order=order,
            terminal=terminal,
            amount=charge,
            idempotency_key=key,
        )
    except PosTerminalBusy as exc:
        raise PosPaymentError(
            "De pinautomaat is nog bezig met de vorige betaling. Druk die weg op het "
            "apparaat en probeer opnieuw."
        ) from exc
    except PosIntentConflict as exc:
        raise PosPaymentError("Er loopt al een pinbetaling voor deze bestelling.") from exc

    payment = reservation.payment
    if payment.provider_creation_status == Payment.PROVIDER_CREATION_SUBMITTED:
        return payment

    try:
        submission = provider.submit(
            session,
            order=order,
            terminal=terminal,
            payment=payment,
            charge=charge,
            webhook_url=webhook_url,
            key=key,
        )
    except TerminalSubmitError as exc:
        record_pos_creation_error(payment, definitive=exc.definitive)
        logger.error("mollie_pos_payment_failed", order_number=order.order_number, error=str(exc))
        # De aanbieder zegt zelf dat de terminal nog bezig is: dat mag de kassier weten.
        raise PosPaymentError(_start_error_message(provider, exc)) from exc

    try:
        payment = store_pos_submission(
            payment,
            submission.provider_id,
            field=provider.reference_field,
            provider_key=provider.key,
        )
    except PosIntentConflict as exc:
        raise PosPaymentError("De pinterminal kon niet veilig worden vastgelegd.") from exc
    logger.info(
        "mollie_pos_payment_created",
        order_number=order.order_number,
        mollie_id=submission.provider_id,
        terminal_id=terminal.mollie_terminal_id,
    )
    return payment


def close_expired_pos_payment(service: PaymentService, payment: Payment) -> bool:
    """Sluit een POS-betaling af waarvan de Mollie-vervaltijd voorbij is. True = afgesloten.

    Een pinopdracht die de terminal nooit bereikte blijft bij Mollie op ``open`` staan,
    soms weken: de terminal ziet 'm niet, wij mogen 'm niet intrekken en Mollie ruimt 'm
    niet op. Navragen levert dus elke ronde weer ``pending``, en op een bestelling die
    gewoon doorleeft (een afhaalorder blijft ``ready_pickup``) wordt dat record nooit
    opgeruimd.

    Voorbij de vervaltijd valt er niets meer te innen, dus dan mag het record lokaal op
    ``expired``. Dat gebeurt op Mollie's eigen ``expiresAt``, niet op onze klok.

    Fail-closed:
    - alleen een POS-betaling die nog op ``pending`` staat; een betaalde betaling wordt
      nooit geraakt.
    - ontbrekende of onleesbare vervaltijd telt als nog geldig (``mollie_payment_expired``).
    - een Mollie-leesfout sluit niets af; de volgende ronde probeert het opnieuw.
    """
    if payment.method != POS_METHOD or payment.status != "pending":
        return False
    mollie_id = payment.mollie_payment_id
    if not mollie_id:
        return False
    try:
        mollie_payment = service.client.payments.get(mollie_id)
    except MollieError:
        return False  # leesfout: nooit lokaal afsluiten wat we niet konden lezen
    if not mollie_payment_expired(mollie_payment):
        return False
    try:
        set_pin_attempt_status(
            payment,
            "expired",
            source=SOURCE_CLEANUP,
            verdict=Verdict.EXPIRED,
            detail={"reason": "provider_expiry_passed"},
        )
    except PinTransitionRefused:
        return False  # intussen betaald: nooit een betaalde betaling afsluiten
    logger.info(
        "expired_pos_payment_closed",
        mollie_id=mollie_id,
        order_number=payment.order.order_number if payment.order else "",
    )
    return True


def cancel_orphan_pos_payments(order: Order) -> int:
    """Zet openstaande (pending) POS-``Payment``s van ``order`` LOKAAL op ``cancelled``.

    Vangnet tegen weeskinderen: wordt een order buiten de pin-webhook om afgehandeld
    (afgerekend via contant/andere methode, of geannuleerd) terwijl er nog een pin
    openstond, dan blijft anders een pending POS-``Payment`` achter. Die triggert de
    dubbele-pin-grendel (``create_pos_payment``: "Er loopt al een pinbetaling")
    onterecht en vertroebelt het beeld.

    Lokaal afsluiten mag alleen als de stekker dat zegt (``orphan_may_close_locally``). Bij
    een aanbieder waar de klant daarna nog kan betalen (CCV) gaat de pin opzij en blijft hij
    leven tot de aanbieder zelf een uitspraak doet; die telt niet mee in het aantal.

    Bij Mollie alleen LOKAAL: een ``open`` Mollie terminal-payment is niet via de API te
    annuleren (``is_cancelable=False``, geverifieerd 2026-07-05 en opnieuw 2026-08-21,
    in test- en live-modus vanaf seconde nul). Mollie ruimt zijn eigen open betaling
    NIET op: opdrachten van 12 juli stonden op 21 augustus nog steeds op ``open``. Het
    opruimen van zulke zombies doet ``close_expired_pos_payment`` zodra hun vervaltijd
    voorbij is. Raakt NOOIT een ``paid`` Payment (filtert strikt op
    ``status="pending"``). Retourneert het aantal opgeruimde payments.
    """
    opgeruimd = 0
    for payment in order.payments.filter(method=POS_METHOD, status="pending"):
        if not _orphan_may_close_locally(payment):
            _set_orphan_aside(payment)
            continue
        try:
            set_pin_attempt_status(
                payment, "cancelled", source=SOURCE_CLEANUP, detail={"reason": "order_settled"}
            )
        except PinTransitionRefused:
            continue  # intussen betaald: laten staan
        opgeruimd += 1
    return opgeruimd


def _orphan_may_close_locally(payment: Payment) -> bool:
    """Mag deze lopende pin lokaal dicht? De stekker beslist; onbekend is nee.

    Een poging zonder aanbiederkenmerk (gereserveerd, of onzeker verstuurd) volgt het
    bestaande gedrag en gaat lokaal dicht: zonder kenmerk is de aanbieder niet te bepalen.
    """
    try:
        provider = provider_for_payment(payment)
    except ImproperlyConfigured:
        return False
    if provider is None:
        return True
    return getattr(provider, "orphan_may_close_locally", False) is True


def _set_orphan_aside(payment: Payment) -> None:
    """Zet een pin opzij die bij zijn aanbieder nog kan leven (ADR-0020 regel 5).

    Hij blijft ``pending``: de kassa wacht er niet meer op en hij blokkeert niets, maar de
    statuscheck, een notificatie of de opruimtaak laat de echte uitkomst nog landen.
    """
    updated = Payment.objects.filter(
        pk=payment.pk, status="pending", pos_set_aside_at__isnull=True
    ).update(pos_set_aside_at=timezone.now())
    if updated:
        record_pin_event(
            payment,
            kind=PinAttemptEvent.KIND_SET_ASIDE,
            source=SOURCE_CLEANUP,
            from_state=pin_attempt_state(payment),
            detail={"reason": "order_settled"},
        )
