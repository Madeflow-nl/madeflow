"""Kassa-pin-flow (mollie-pinterminal COMMIT_8): start/annuleer een POS-betaling.

Spiegelt de QR-flow (``kassa.services.checkout``): waar QR een ``checkout_url``
als code toont, stuurt deze flow de fysieke Mollie-terminal aan. De order wordt
NIET hier op betaald gezet - dat doet de Mollie-webhook (fail-closed), net als bij
QR; ``pin_status`` leest alleen de order-status (``qr_sale_state``, methode-neutraal).

Laag-scheiding (ADR-0002): de views (``kassa.views_pin_terminal``) doen alleen HTTP;
het bouwen van de order + het aansturen/annuleren van de terminal woont hier. Het
betaal-vangnet (eigen-key, bij-tenant-horende terminal, idempotentie) zit in
``payments.services_terminal.create_pos_payment`` (COMMIT_7).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext

from customers.services import get_or_create_counter_customer
from kassa.models import KassaSettings
from kassa.services.checkout import effective_free_amount_cap
from kassa.services.kassa_korting import (
    KORTING_PIN_NUL,
    KassaKorting,
    KortingError,
    apply_kassa_korting,
    prepare_kassa_korting,
)
from kassa.services.verkoper import markeer_verkoper
from orders.models import Order, OrderCreatedVia
from orders.services.line_input import line_input_from_payload
from orders.services.order_create import create_order
from payments.models import HAS_PROVIDER_REFERENCE_Q, Payment, PinAttemptEvent
from payments.pin_attempt import StopOutcome, decide_stop, pin_attempt_state
from payments.pin_attempt_log import (
    SOURCE_CASHIER,
    SOURCE_STOP,
    PinTransitionRefused,
    record_pin_event,
    set_pin_attempt_status,
)
from payments.services_terminal import POS_METHOD, create_pos_payment
from payments.terminal_providers import (
    order_payment_method_for,
    provider_for_payment,
    reference_of,
)

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

    from core.models import Tenant
    from kassa.models import KassaTrustedDevice
    from orders.services.losse_bon import LosseBon


class PinSaleError(Exception):
    """Een pin-flow-actie kan niet (nette, niet-technische melding voor de kassier).

    Bewust gescheiden van de technische faal (Mollie-/config-fout): die bubbelt
    ruw door zodat de view 'm op 502 mapt, terwijl ``PinSaleError`` een
    correctie-melding is (geen terminal gekozen, order al betaald) -> 400/409.
    """


@dataclass
class PinStartResult:
    order: Order
    payment: Payment
    created: bool


def start_pin_sale(
    *,
    tenant: Tenant,
    device: KassaTrustedDevice,
    lines: list[dict[str, Any]],
    idempotency_key: UUID,
    webhook_url: str,
    receipt_email: str = "",
    price_category_slug: str = "retail",
    actor: AbstractBaseUser | AnonymousUser | None = None,
    losse_bon: LosseBon | None = None,
    korting: KassaKorting | None = None,
) -> PinStartResult:
    """Bouw de counter-order en start de POS-betaling op de gekozen terminal.

    Waarheids-contract (fail-closed, idempotent):
    - ``device.selected_terminal`` MOET gezet zijn (de kassier koos een terminal,
      COMMIT_6); leeg -> ``PinSaleError`` *voordat* er een order ontstaat (geen
      wees-order). ``create_pos_payment`` herhaalt deze check als vangnet.
    - Idempotent op ``idempotency_key``: een herhaalde submit (dubbelklik) hergebruikt
      de bestaande order en - via ``create_pos_payment`` - de bestaande Payment;
      geen tweede order en geen tweede Mollie-call.
    - De order wordt NIET hier op betaald gezet; dat doet de webhook.
    - ``losse_bon`` (extra's bij een afhaalorder): order op naam van die klant,
      tegen diens prijs; zonder op de toonbankklant.

    Raises:
        PinSaleError: geen terminal gekozen op dit toestel.
        PosPaymentError / ImproperlyConfigured: door ``create_pos_payment`` (geen
            eigen key, terminal van een andere tenant, of een Mollie-API-fout) -
            de view mapt die op 502.
    """
    if device.selected_terminal is None:
        raise PinSaleError(gettext("Kies eerst een pinterminal op dit toestel."))

    # audit: geen gebruikersactie - de pin-start logt de view (pin_start,
    # kassa_pinbetaling_gestart, mét request/actor); de afgeronde verkoop logt
    # finalize_counter_order_after_payment (webhook). Hier geen losse log_activity.
    # Idempotent: bestaande order met deze key -> hergebruik (create_pos_payment is
    # zelf idempotent op de payment-key en geeft de bestaande Payment terug).
    existing = Order.objects.for_tenant(tenant).filter(idempotency_key=idempotency_key).first()
    if existing is not None:
        payment = create_pos_payment(
            order=existing, device=device, webhook_url=webhook_url, idempotency_key=idempotency_key
        )
        return PinStartResult(order=existing, payment=payment, created=False)

    # Per-tenant plafond voor een vrij bedrag (zelfde bron als de contant/pin-checkout).
    cap = effective_free_amount_cap(KassaSettings.objects.filter(tenant=tenant).first())
    line_inputs = [line_input_from_payload(line, amount_cap=cap) for line in lines]
    # De betaalwijze volgt de aanbieder van de terminal. Bij Mollie is dat "mollie": de
    # POS-betaling settelt via de Mollie-payout, net als QR (de payout-matching keyt op
    # Payment.mollie_payment_id). Een onbekende aanbieder stopt hier, vóór de bestelling.
    betaalwijze = order_payment_method_for(device.selected_terminal)
    voorbereid = prepare_kassa_korting(tenant, korting, payment_method=betaalwijze)

    with transaction.atomic():
        order, _token = create_order(
            customer=losse_bon.customer if losse_bon else get_or_create_counter_customer(tenant),
            account=losse_bon.account if losse_bon else None,
            lines=line_inputs,
            fulfilment_type="counter",
            payment_method=betaalwijze,
            tenant=tenant,
            price_category_slug=losse_bon.price_category_slug if losse_bon else price_category_slug,
            notes=losse_bon.notes if losse_bon else "",
            created_via=OrderCreatedVia.KASSA,
            idempotency_key=str(idempotency_key),
            actor=actor,
            promo=voorbereid.promo,
        )
        apply_kassa_korting(order, voorbereid, user=actor)
        markeer_verkoper(order, actor, device)
        if order.total is not None and order.total <= 0:
            # Een pinterminal kan geen EUR 0 afrekenen; dan rolt alles terug.
            raise KortingError(KORTING_PIN_NUL)
        if receipt_email:
            order.receipt_email = receipt_email
            order.save(update_fields=["receipt_email", "updated_at"])

    # Mollie-call buiten de transactie (geen DB-lock tijdens HTTP); fail-closed in
    # create_pos_payment (eigen-key + bij-tenant-horende terminal + idempotentie).
    payment = create_pos_payment(
        order=order, device=device, webhook_url=webhook_url, idempotency_key=idempotency_key
    )
    return PinStartResult(order=order, payment=payment, created=True)


def stop_pos_payment(tenant: Tenant, pos_payment: Payment) -> None:
    """Stop de openstaande POS-betaling, en zet 'm opzij als de aanbieder het intrekken weigert.

    De uitspraak van de aanbieder wordt eerst gelezen, want dit pad wordt gebruikt door
    de toonbankverkoop, die de order daarna op ``cancelled`` zet. Zonder die lezing zou
    een klant die net getikt heeft betalen op een geannuleerde order. De beslissing zelf
    is aanbieder-neutraal (``payments.pin_attempt.decide_stop``, ADR-0020):

    - al betaald/geautoriseerd -> ``PinSaleError`` (NOOIT annuleren; het geld is binnen).
      Vangt ook de race waarin de webhook de lokale ``Payment`` nog niet bijwerkte.
    - bij de aanbieder al ingetrokken/verlopen/mislukt -> lokaal meebewegen (terminal is
      al vrij).
    - bewezen ingetrokken -> lokaal ``cancelled``.
    - niet in te trekken en nog niet afgerond -> de poging wordt opzij gezet
      (``set_aside_pin_payment``): de betaling blijft ``pending`` zodat de webhook 'm
      alsnog kan afronden, maar hij houdt geen volgende pin meer tegen. Bij Mollie is dit
      voor ``pointofsale`` altijd de uitkomst (``is_cancelable`` staat vanaf seconde nul
      op False, gemeten 21 augustus 2026).

    Een échte aanbieder-/netwerkfout bubbelt ruw door (view -> 502): fail-closed, we
    markeren NOOIT lokaal geannuleerd wat bij de aanbieder nog leeft.
    """
    order_id = pos_payment.order_id
    if order_id is None:  # een POS-betaling hangt altijd aan een order (CheckConstraint)
        raise PinSaleError(gettext("Deze betaling hoort niet bij een bestelling."))

    provider = provider_for_payment(pos_payment)
    if provider is None:  # zonder aanbieder-kenmerk valt er niets te lezen of te stoppen
        raise PinSaleError("Deze betaling is nog niet bij de pinautomaat aangekomen.")

    reading = provider.read(tenant, pos_payment)
    # Eén poging tot intrekken per pin: staat hij al opzij, dan is die poging geweest.
    # Herhaald drukken leest alleen nog de uitspraak en vraagt de aanbieder niets opnieuw.
    al_geprobeerd = pos_payment.pos_set_aside_at is not None
    outcome = decide_stop(
        reading.verdict,
        lambda: False if al_geprobeerd else provider.cancel(tenant, pos_payment, reading),
    )

    if outcome is StopOutcome.ALREADY_PAID:
        raise PinSaleError(
            gettext("Deze betaling is al voltooid en kan niet meer geannuleerd worden.")
        )
    if outcome is StopOutcome.REFUSED:
        # Vastleggen wat de aanbieder zei vóór het opzij zetten: bij een geschil moet terug
        # te lezen zijn dat hij nog leefde en het intrekken weigerde.
        record_pin_event(
            pos_payment,
            kind=PinAttemptEvent.KIND_STOP_REFUSED,
            source=SOURCE_STOP,
            from_state=pin_attempt_state(pos_payment),
            verdict=reading.verdict,
        )
        set_aside_pin_payment(tenant=tenant, order_id=order_id)
        return
    try:
        set_pin_attempt_status(
            pos_payment, "cancelled", source=SOURCE_STOP, verdict=reading.verdict
        )
    except PinTransitionRefused as exc:  # de webhook was net eerder: het geld is binnen
        raise PinSaleError(
            gettext("Deze betaling is al voltooid en kan niet meer geannuleerd worden.")
        ) from exc


def _stop_pos_payment_at_mollie(tenant: Tenant, pos_payment: Payment, mollie_id: str) -> None:
    """Compat-naam voor ``stop_pos_payment``; tests patchen deze naam.

    ``mollie_id`` wordt niet meer gebruikt: de aanbieder en zijn kenmerk volgen uit de
    betaling zelf. De neutrale naam vervangt deze zodra die tests meeverhuizen.
    """
    stop_pos_payment(tenant, pos_payment)


def set_aside_pin_payment(*, tenant: Tenant, order_id: int) -> Payment | None:
    """Zet een lopende pinpoging opzij: de kassa wacht er niet langer op.

    Nodig omdat een pinopdracht bij Mollie niet in te trekken is: ``is_cancelable``
    staat voor ``pointofsale`` vanaf seconde nul op False (gemeten 21 augustus 2026,
    in test- en live-modus). Wachten op Mollie betekent dus altijd wachten op de
    vervaltijd van vijftien minuten. Opzij zetten is veilig: een opdracht die de
    terminal nooit bereikte komt daar ook na het aanzetten niet meer op het scherm,
    en een terminal die wél luistert annuleert een tweede opdracht zelf binnen
    zeventien seconden.

    Waarheids-contract (fail-closed, tenant-isolatie, idempotent):
    - De betaling blijft op ``pending``. Bewust: een eindstatus laat de webhook een
      alsnog binnenkomende betaling stil negeren (``payments/services.py``,
      terminal-status-guard) en er is geen enkel ander vangnet dat geld op een
      doodverklaarde opdracht opmerkt. Alleen het tijdstempel wordt gezet.
    - Order buiten deze tenant -> ``PinSaleError`` (scoping via ``for_tenant``).
    - Een order die al voldaan is (``outstanding_balance <= 0``) of een POS-betaling
      die al ``paid``/``refunded`` is -> ``PinSaleError``: geld dat binnen is of
      binnenkwam mag nooit stil verdwijnen. Een deels vooruitbetaalde afhaalorder met
      een openstaand restant mag wél, want daar is de pinpoging voor het restant en
      raakt het opzij zetten het al betaalde deel niet.
    - Idempotent, en tolerant voor wat al klaar is: een tweede aanroep laat het
      bestaande tijdstempel staan, een betaling die al dood is (weggedrukt op het
      apparaat, of verlopen) levert geen fout op, en loopt er niets dan is de uitkomst
      ``None``. De kassier drukte op Annuleren en dat is in al die gevallen al waar;
      een fout zou zijn enige uitweg blokkeren.

    Raises:
        PinSaleError: onbekende order, order al voldaan, of een betaling waar het
            geld al (mogelijk) binnen is.
    """
    from core.services.activity_log import log_activity

    order: Order | None = Order.objects.for_tenant(tenant).filter(pk=order_id).first()
    if order is None:
        raise PinSaleError(gettext("Onbekende order."))
    if order.outstanding_balance <= 0:
        raise PinSaleError(gettext("Deze bestelling is al voldaan; afbreken kan niet."))

    with transaction.atomic():
        pos_payment = (
            Payment.objects.select_for_update()
            .filter(HAS_PROVIDER_REFERENCE_Q, order=order, method=POS_METHOD)
            .order_by("-created_at")
            .first()
        )
        if pos_payment is None:
            return None
        if pos_payment.pos_set_aside_at is not None:
            return pos_payment  # al opzij gezet: niets te doen, niets te loggen
        if pos_payment.status in ("paid", "refunded"):
            raise PinSaleError(
                gettext("Deze betaling is al voltooid en kan niet opzij gezet worden.")
            )
        if pos_payment.status != "pending":
            # Al dood (weggedrukt op het apparaat, of verlopen en opgeruimd door
            # check_pending_payments): er valt niets opzij te zetten, maar dat is geen
            # fout. Wel doorlopen, anders strandt de afbreek-knop van de kassier op een
            # betaling die allang weg is en blijft de settle-marker staan.
            return pos_payment
        pos_payment.pos_set_aside_at = timezone.now()
        pos_payment.save(update_fields=["pos_set_aside_at", "updated_at"])

    record_pin_event(
        pos_payment,
        kind=PinAttemptEvent.KIND_SET_ASIDE,
        source=SOURCE_CASHIER,
        from_state=pin_attempt_state(pos_payment),
    )

    log_activity(
        tenant=tenant,
        actor=None,
        action="kassa_pinpoging_opzij_gezet",
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or "",
    )
    return pos_payment


def cancel_pin_sale(*, tenant: Tenant, order_id: int) -> Order:
    """Annuleer een onbetaalde pin-order: stop de terminal + zet de order op cancelled.

    Fail-closed:
    - Onbekende order of een al betaalde order -> ``PinSaleError`` (nooit een
      betaalde verkoop annuleren; het geld is dan binnen).
    - De openstaande POS-``Payment`` wordt eerst gestopt
      (``_stop_pos_payment_at_mollie``): die leest de échte Mollie-status en cancelt
      alleen wat annuleerbaar is. Voor ``pointofsale`` weigert Mollie dat altijd, dus
      in de praktijk wordt de poging opzij gezet: hij blijft ``pending`` zodat de
      webhook 'm alsnog kan afronden, maar blokkeert geen volgende pin. Een
      al-voltooide betaling geeft een nette ``PinSaleError`` (view -> 409); een echte
      Mollie-fout bubbelt door (view -> 502). We markeren NOOIT lokaal geannuleerd wat
      bij Mollie nog leeft.

    Raises:
        PinSaleError: onbekende order, al betaald, of de order-transitie weigert.
        MollieError / ImproperlyConfigured: een echte Mollie-fout (view -> 502).
    """
    # audit: geen gebruikersactie - de annulering wordt vastgelegd door de
    # order-status-transitie naar 'cancelled' (OrderStatusService), net als bij
    # cancel_qr_sale; geen losse log_activity.
    order: Order | None = Order.objects.for_tenant(tenant).filter(pk=order_id).first()
    if order is None:
        raise PinSaleError(gettext("Onbekende order."))
    if order.payments.filter(status="paid").exists() or order.status == "completed":
        raise PinSaleError(gettext("Order is al betaald en kan niet geannuleerd worden."))

    # Stop de terminal: annuleer de openstaande POS-betaling bij Mollie. Pas daarna
    # de lokale staat bijwerken (fail-closed: geen lokale cancel als Mollie weigert).
    pos_payment = (
        order.payments.filter(HAS_PROVIDER_REFERENCE_Q, method=POS_METHOD, status="pending")
        .order_by("-created_at")
        .first()
    )
    if pos_payment is not None and (reference := reference_of(pos_payment)):
        _stop_pos_payment_at_mollie(tenant, pos_payment, reference)

    from orders.services.order_status import InvalidTransitionError, OrderStatusService

    try:
        OrderStatusService().transition(
            order, "cancelled", via="system", reason="Kassa pinbetaling geannuleerd"
        )
    except InvalidTransitionError as exc:
        raise PinSaleError(gettext("Order kan niet geannuleerd worden.")) from exc
    return order
