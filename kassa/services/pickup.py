"""Kassa-afhalen: een bestaande afhaal-order afrekenen + als afgehaald markeren.

Hergebruikt de bestaande bouwstenen (geen drift):
- ``record_counter_payment`` (volledig totaal) / ``record_counter_delta_payment``
  (restbedrag op een vooruitbetaalde order) voor contant/pin.
- ``PaymentService.create_payment`` (Mollie) voor de QR-betaling, net als verkoop.
- ``OrderStatusService`` voor de ``-> completed`` (afgehaald) transitie.
- ``orders.services.receipt.send_receipt_email`` voor de optionele bon.

Twee betaalpaden, net als de verkoop-modus:
- Contant/pin = synchroon: :func:`settle_pickup` legt de betaling vast (indien
  nodig) en zet de order in EEN atomaire handeling op ``completed`` (afgehaald).
- QR = asynchroon: :func:`start_qr_for_pickup` maakt een Mollie-payment tegen de
  bestaande order en zet de marker ``kassa_settle_on_payment``; de Mollie-webhook
  rondt af via ``finalize_kassa_pickup_after_payment`` (ook als de kassa-tablet
  intussen is weggeklikt).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction
from django.utils.translation import gettext

from core.constants import COUNTER_PAYMENT_METHODS
from core.logging import get_logger
from orders.models import Order
from orders.services.audit import log_kassa_pickup_settle
from orders.services.kassa_settle_marker import set_kassa_settle_marker
from orders.services.order_status import InvalidTransitionError, OrderStatusService

if TYPE_CHECKING:
    from uuid import UUID

    from core.models import Tenant
    from kassa.models import KassaTrustedDevice

logger = get_logger(__name__)

# Acties (allowlist, gedeeld met de serializer-laag).
ACTION_MARK_PICKED_UP = "mark_picked_up"
ACTION_SETTLE_AND_PICKUP = "settle_and_pickup"
PICKUP_ACTIONS = (ACTION_MARK_PICKED_UP, ACTION_SETTLE_AND_PICKUP)


class PickupSettleError(Exception):
    """Een afhaal-order kan niet afgerekend/afgehaald worden."""


def _get_pickup_order(tenant: Tenant, order_id: int) -> Order:
    """Haal een afhaal-order tenant-scoped op (fail-closed bij onbekend)."""
    order: Order | None = (
        Order.objects.for_tenant(tenant).filter(pk=order_id, fulfilment_type="pickup").first()
    )
    if order is None:
        raise PickupSettleError(gettext("Onbekende afhaal-order."))
    return order


def _refuse_sats_order(order: Order) -> None:
    """Sats-korting zonder bitcoinbetaling: geen QR of pin, vóór marker of betaling.

    De bitcoin-kassaroute (``kassa.services.bitcoin_sale``) blijft open.
    """
    from promotions.services.policy import SatsOrderBitcoinOnly, refuse_non_bitcoin_payment

    try:
        refuse_non_bitcoin_payment(order)
    except SatsOrderBitcoinOnly as exc:
        raise PickupSettleError(str(exc)) from exc


def settle_pickup(
    *,
    tenant: Tenant,
    order_id: int,
    action: str,
    method: str = "",
    receipt_email: str = "",
    expected_total: Decimal | None = None,
    amount: Decimal | None = None,
) -> Order:
    """Reken een afhaal-order af en/of markeer 'm als afgehaald (``completed``).

    Met ``amount`` kleiner dan het saldo is het een deel (splitsen): dat wordt geboekt en
    de bestelling blijft klaarstaan met de rest. Alleen het laatste deel rondt af.

    - ``mark_picked_up``: er staat niets meer open -> alleen ``completed``.
      Fail-closed: weigert zolang er een openstaand saldo is (een vooruitbetaalde
      order die er via upsell extra artikelen bij kreeg moet eerst afgerekend).
      Uitzondering: een ``on_account``-order mag met openstaand saldo afgegeven
      worden (loopt via de factuur, niet aan de balie); cod/onbetaald niet.
    - ``settle_and_pickup``: int het OPENSTAAND SALDO contant/pin EN zet
      ``completed`` in EEN atomaire handeling. Een volledig onbetaalde order =
      het hele totaal (``record_counter_payment``); een restbedrag op een al
      (online) betaalde order = alleen het saldo, met behoud van payment_method
      (``record_counter_delta_payment``). Fail-closed bij saldo <= 0.

    ``expected_total`` (het op het scherm getoonde totaal) wordt bij een afrekening
    ONDER lock vergeleken met het actuele ordertotaal; wijkt het af (bv. de
    backoffice paste de order intussen aan), dan faalt de afrekening met een nette
    melding i.p.v. stil een ander bedrag te innen. Optioneel (interne callers
    zonder UI mogen het weglaten).

    Idempotent: een order die al ``completed`` is wordt teruggegeven zonder tweede
    betaling of transitie. Tenant-scoped. Optionele bon naar ``receipt_email``.

    Raises:
        PickupSettleError: bij onbekende order/actie, ongeldige methode, een
            openstaand saldo bij ``mark_picked_up``, geen openstaand saldo bij
            ``settle_and_pickup``, een gewijzigd totaal, of een verboden transitie.
    """
    from payments.counter_payment_service import CounterPaymentError

    if action not in PICKUP_ACTIONS:
        raise PickupSettleError(gettext("Onbekende actie: %(actie)s.") % {"actie": repr(action)})

    order = _get_pickup_order(tenant, order_id)

    with transaction.atomic():
        # tenant-unscoped: order.pk komt uit _get_pickup_order(tenant, order_id), die for_tenant afdwingt.
        locked: Order = Order.objects.select_for_update().get(pk=order.pk)

        # Idempotent: al afgehaald -> klaar, geen tweede handeling.
        if locked.status == "completed":
            return locked

        if action == ACTION_SETTLE_AND_PICKUP:
            if method not in COUNTER_PAYMENT_METHODS:
                raise PickupSettleError(
                    gettext("Ongeldige betaalmethode: %(methode)s.") % {"methode": repr(method)}
                )
            if expected_total is not None and expected_total != locked.total:
                raise PickupSettleError(
                    gettext(
                        "Order is gewijzigd sinds het scherm laadde. Ververs en probeer opnieuw."
                    )
                )
            outstanding = locked.outstanding_balance
            if _boek_deel(locked, method, outstanding, amount):
                return locked
            if outstanding <= 0:
                if locked.paid_via_split_parent:
                    # Grendel (COMMIT_7b): de moeder-portie is al voldaan; nooit een
                    # tweede keer innen op een betaald split-kind. Alleen afgeven
                    # (mark_picked_up, outstanding 0) is toegestaan.
                    raise PickupSettleError(
                        gettext("Al betaald via de samengestelde bestelling; alleen afgeven.")
                    )
                raise PickupSettleError(gettext("Er staat geen bedrag open om af te rekenen."))
            try:
                _boek_rest(locked, method, outstanding)
            except CounterPaymentError as exc:
                raise PickupSettleError(str(exc)) from exc
        else:  # ACTION_MARK_PICKED_UP
            # Fail-closed: alleen markeren als er niets meer openstaat. Een
            # vooruitbetaalde order die er via upsell extra artikelen bij kreeg
            # heeft een restbedrag en moet eerst afgerekend worden (anti-footgun).
            # Uitzondering: een op-rekening-order (on_account) hoort NIET aan de
            # balie betaald te worden (loopt via de factuur), dus die mag met een
            # openstaand saldo wel afgegeven worden. cod/onbetaald blijven geweigerd.
            if locked.outstanding_balance > 0 and (locked.payment_method or "") != "on_account":
                raise PickupSettleError(gettext("Er staat nog een bedrag open; reken eerst af."))

        try:
            OrderStatusService().transition(
                locked, "completed", via="kassa", reason="Afgehaald aan de kassa"
            )
        except InvalidTransitionError as exc:
            raise PickupSettleError(gettext("Order kan niet op afgehaald gezet worden.")) from exc

        log_kassa_pickup_settle(locked, kassa_action=action, method=method, total=locked.total)

        # C1-vangnet: rekende de kassier toch contant/anders af terwijl er nog een pin
        # openstond, dan mag die pending POS-Payment geen wees worden (anders triggert
        # de dubbele-pin-grendel onterecht). Lokaal opruimen; nooit een paid Payment.
        from payments.services_terminal import cancel_orphan_pos_payments

        cancel_orphan_pos_payments(locked)

    # record_counter_payment muteert een eigen gelockte kopie; haal de verse
    # waarden op zodat de teruggegeven order o.a. payment_method klopt.
    locked.refresh_from_db()

    # Bon via de queue (garantie + dead-letter); mag de afhandeling nooit breken.
    if receipt_email:
        from orders.services.receipt import enqueue_receipt

        try:
            enqueue_receipt(locked, receipt_email)
        except Exception:
            logger.exception("kassa_pickup_settle_receipt_failed", order_number=locked.order_number)

    return locked


def _boek_rest(locked: Order, method: str, outstanding: Decimal) -> None:
    """Int het hele openstaande saldo aan de balie, met de juiste betaalwijze op de order.

    Raises:
        CounterPaymentError: zie de drie betaalfuncties.
    """
    from payments.counter_payment_service import (
        record_counter_delta_payment,
        record_counter_payment,
        record_counter_split_payment,
    )

    if locked.amount_paid > 0 and _nog_zonder_betaalwijze(locked):
        # Laatste deel van een afhaalorder die bij afhalen betaalt (eerder een deel of een
        # cadeaubon): de deelbetaling zet de betaalwijze zodra alles binnen is. Met de delta
        # bleef hij op cod en las als onbetaald.
        record_counter_split_payment(order=locked, method=method, amount=outstanding)
    elif locked.amount_paid > 0 or locked.paid_via_split_parent:
        # Restbedrag op een al (deels) betaalde order na een upsell/edit: alleen het saldo
        # innen en payment_method bewaren. Geldt ook voor een betaald split-kind (geen eigen
        # Payment, wél via de moeder gedekt) dat ná de split is opgehoogd: alléén het
        # restbedrag, de moeder-portie blijft beschermd.
        record_counter_delta_payment(order=locked, method=method, amount=outstanding)
    else:
        # Volledig onbetaalde order: volledige toonbankbetaling (zet payment_method op het
        # instrument t.b.v. de dagomzet-split).
        record_counter_payment(order=locked, method=method, amount=locked.total)


def _nog_zonder_betaalwijze(order: Order) -> bool:
    """Betaalt deze bestelling bij afhalen en staat de betaalwijze nog niet vast?"""
    from core.constants import PAY_AT_PICKUP_METHOD, UNSETTLED_PAYMENT_METHODS

    if order.paid_via_split_parent:
        return False
    return (order.payment_method or "") in (*UNSETTLED_PAYMENT_METHODS, PAY_AT_PICKUP_METHOD)


def _boek_deel(locked: Order, method: str, outstanding: Decimal, amount: Decimal | None) -> bool:
    """Boek een deel van het saldo (splitsen); ``False`` als het geen deel maar alles is."""
    from payments.counter_payment_service import (
        CounterPaymentError,
        record_counter_split_payment,
    )

    if outstanding <= 0 or amount is None or _deel(outstanding, amount) >= outstanding:
        return False
    try:
        record_counter_split_payment(order=locked, method=method, amount=amount)
    except CounterPaymentError as exc:
        raise PickupSettleError(str(exc)) from exc
    log_kassa_pickup_settle(locked, kassa_action="deelbetaling", method=method, total=amount)
    locked.refresh_from_db()
    return True


def _deel(outstanding: Decimal, amount: Decimal | None) -> Decimal:
    """Het te innen bedrag: het saldo, of het gevraagde deel ervan (splitsen)."""
    from kassa.services.tafel_betalen import deelbedrag
    from kassa.services.tafelplan import TableError

    try:
        return deelbedrag(outstanding, amount)
    except TableError as exc:
        raise PickupSettleError(str(exc)) from exc


@dataclass
class PickupQrResult:
    order: Order
    checkout_url: str
    qr_data_uri: str
    created: bool


def start_qr_for_pickup(
    *,
    tenant: Tenant,
    order_id: int,
    redirect_url: str,
    webhook_url: str,
    receipt_email: str = "",
    expected_total: Decimal | None = None,
    amount: Decimal | None = None,
) -> PickupQrResult:
    """Start een QR-betaling tegen een bestaande, nog onbetaalde afhaal-order.

    Zet de marker ``kassa_settle_on_payment`` zodat de Mollie-webhook de order na
    betaling direct op ``completed`` (afgehaald) zet. Fail-closed: weigert een al
    betaalde of afgeronde order, of een order waarvan het totaal afwijkt van het op
    het scherm getoonde ``expected_total`` (optioneel). Idempotent: een lopende
    (pending) Mollie-payment op de order wordt hergebruikt (dubbelklik -> zelfde QR).
    """
    from kassa.services.checkout import _qr_data_uri
    from payments.models import Payment
    from payments.services import PaymentService
    from payments.services_terminal import POS_METHOD

    order = _get_pickup_order(tenant, order_id)

    # EUR 0-order (bijv. 100%-kortingsklant): geen Mollie nodig. Direct finaliseren
    # (completed + bon) net als de webhook na een betaalde QR - er vuurt geen
    # webhook. Vóór de outstanding-guard hieronder, die een EUR 0-order anders
    # misleidend als "al betaald of afgerond" weigert (total 0 = niets te betalen,
    # niet: al afgerekend). Onderscheid op order.total (gratis), niet op outstanding.
    if order.total is not None and order.total <= 0:
        return _finalize_zero_amount_pickup(order, redirect_url, receipt_email)
    _refuse_sats_order(order)

    # Saldo-bewust: een al (deels) betaalde order mag QR doen voor het RESTBEDRAG
    # (afhaal-upsell op een Mollie-vooruitbetaalde order). Weiger alleen als er
    # niets meer openstaat of de order al afgerond/geannuleerd is.
    outstanding = order.outstanding_balance
    if outstanding <= 0 or order.status in ("completed", "cancelled"):
        raise PickupSettleError(gettext("Order is al betaald of afgerond."))
    if expected_total is not None and expected_total != order.total:
        raise PickupSettleError(
            gettext("Order is gewijzigd sinds het scherm laadde. Ververs en probeer opnieuw.")
        )

    # Idempotent: hergebruik een lopende QR-betaling (dubbelklik). Een POS-betaling
    # heeft ook een mollie_payment_id maar geen checkout_url, dus die uitsluiten:
    # anders levert "Online (QR)" na een afgebroken pin een LEGE QR op (de pinpoging
    # blijft bewust pending) en wacht het scherm op een betaling die nooit bestond.
    existing: Payment | None = (
        order.payments.filter(status="pending", mollie_payment_id__isnull=False)
        .exclude(method=POS_METHOD)
        .order_by("-created_at")
        .first()
    )
    bedrag = _deel(outstanding, amount)
    if existing is not None and existing.amount == bedrag:
        url = str((existing.metadata or {}).get("checkout_url", ""))
        return PickupQrResult(
            order=order, checkout_url=url, qr_data_uri=_qr_data_uri(url), created=False
        )

    # Marker + optioneel bon-adres vóór de betaling (de webhook leest ze later).
    if receipt_email:
        order.receipt_email = receipt_email
    set_kassa_settle_marker(
        order,
        True,
        via="kassa_pickup_qr_start",
        reason="QR-betaling gestart tegen afhaal-order",
        extra_update_fields=["receipt_email"],
    )

    # Token in de redirect: de bedankpagina (COMMIT_3) resolvet hiermee de order.
    # De idempotente tak hierboven hergebruikt de bestaande payment, waarvan de
    # redirect-URL dit token al bevat.
    redirect_url = f"{redirect_url.rstrip('/')}/{order.tracking_token}/"

    # Mollie-call buiten een transactie (geen DB-lock tijdens de HTTP-call).
    # Reken het OPENSTAAND SALDO af, niet het volledige totaal: bij een upsell op
    # een vooruitbetaalde order betaalt de klant alleen het verschil online.
    payment, checkout_url = PaymentService(tenant=tenant).create_payment(
        order=order, redirect_url=redirect_url, webhook_url=webhook_url, amount=bedrag
    )
    payment.metadata = {**(payment.metadata or {}), "checkout_url": checkout_url}
    payment.save(update_fields=["metadata", "updated_at"])

    return PickupQrResult(
        order=order,
        checkout_url=checkout_url,
        qr_data_uri=_qr_data_uri(checkout_url),
        created=True,
    )


def _finalize_zero_amount_pickup(
    order: Order, redirect_url: str, receipt_email: str
) -> PickupQrResult:
    """Rond een EUR 0-afhaalorder direct af (completed + bon), zonder Mollie.

    Zet de ``kassa_settle_on_payment``-marker en laat
    ``finalize_kassa_pickup_after_payment`` dezelfde afronding doen als na een
    betaalde QR-webhook (transitie naar ``completed``, bon naar ``receipt_email``).
    ``settle_zero_amount_order`` dekt het randgeval dat de order nog op ``pending``
    staat (``pending -> processing``); staat de order al op ``processing`` /
    ``ready_pickup``, dan is dat een no-op. ``checkout_url`` wijst naar de
    bedankpagina zodat de kassa daar direct heen navigeert.

    Fail-closed: een al afgeronde/geannuleerde order wordt geweigerd (zelfde
    melding als de saldo-guard). Idempotent via de finalize-helper (status-check
    onder lock): een tweede aanroep doet niets dubbels.
    """
    from kassa.services.checkout import _qr_data_uri
    from orders.services.order_creation_flow import (
        finalize_kassa_pickup_after_payment,
        settle_zero_amount_order,
    )

    if order.status in ("completed", "cancelled"):
        raise PickupSettleError(gettext("Order is al betaald of afgerond."))

    order.kassa_settle_on_payment = True
    if receipt_email:
        order.receipt_email = receipt_email
    order.save(update_fields=["kassa_settle_on_payment", "receipt_email", "updated_at"])

    thanks_url = f"{redirect_url.rstrip('/')}/{order.tracking_token}/"

    with transaction.atomic():
        settle_zero_amount_order(order)
        finalize_kassa_pickup_after_payment(order)

    order.refresh_from_db()
    return PickupQrResult(
        order=order,
        checkout_url=thanks_url,
        qr_data_uri=_qr_data_uri(thanks_url),
        created=True,
    )


@dataclass
class PickupPinResult:
    order: Order
    amount: Decimal
    terminal_label: str


def start_pin_for_pickup(
    *,
    tenant: Tenant,
    order_id: int,
    device: KassaTrustedDevice,
    webhook_url: str,
    idempotency_key: UUID,
    receipt_email: str = "",
    expected_total: Decimal | None = None,
    amount: Decimal | None = None,
) -> PickupPinResult:
    """Start een pinterminal-betaling tegen een bestaande afhaal-order (saldo).

    Het pin-zusje van :func:`start_qr_for_pickup`, identiek webhook-afgerond: zet de
    marker ``kassa_settle_on_payment`` zodat de Mollie-webhook de order na betaling
    op ``completed`` (afgehaald) zet (``finalize_kassa_pickup_after_payment``), ook
    als de kassa-tablet intussen is weggeklikt. Anders dan ``settle_pickup`` (dat een
    pin direct als betaald boekte zonder de terminal te starten) loopt het geld hier
    écht over de terminal: ``create_pos_payment`` maakt een ``pending`` Payment en de
    betaling telt pas als de webhook 'm op ``paid`` zet.

    Rekent het OPENSTAAND SALDO af (niet het volledige totaal), zodat een
    Mollie-vooruitbetaalde afhaal-order met een afhaal-upsell alleen het verschil op
    de terminal int. Fail-closed: weigert een al-betaalde/afgeronde order, een saldo
    ``<= 0``, of een totaal dat afwijkt van het op het scherm getoonde
    ``expected_total``. De terminal-/key-/tenant-checks zitten in ``create_pos_payment``.

    Idempotent op twee niveaus: ``create_pos_payment`` hergebruikt een betaling met
    dezelfde ``idempotency_key`` (dubbelklik). Een tweede start met een NIEUWE sleutel,
    terwijl er al een levende POS-betaling (pending/paid) op de order loopt, geeft die
    bestaande betaling terug (geen tweede terminal-poging) ZONDER de marker te wissen -
    zo kan een ongeduldige tweede druk de nog levende eerste betaling niet meer slopen.

    Raises:
        PickupSettleError: onbekende order, al betaald/afgerond, saldo <= 0, of een
            gewijzigd totaal.
        PosPaymentError / ImproperlyConfigured: door ``create_pos_payment`` (geen
            gekozen terminal, terminal van een andere tenant, geen eigen Mollie-key).
    """
    from core.services.activity_log import log_activity
    from payments.models import Payment
    from payments.services_terminal import POS_METHOD, create_pos_payment

    order = _get_pickup_order(tenant, order_id)
    outstanding = order.outstanding_balance
    if outstanding <= 0 or order.status in ("completed", "cancelled"):
        raise PickupSettleError(gettext("Order is al betaald of afgerond."))
    if expected_total is not None and expected_total != order.total:
        raise PickupSettleError(
            gettext("Order is gewijzigd sinds het scherm laadde. Ververs en probeer opnieuw.")
        )
    _refuse_sats_order(order)

    # Bestond er VÓÓR deze poging al een levende POS-betaling (pending/paid)? Zo ja,
    # dan is dit een tweede pin-start terwijl de eerste nog loopt (KRS-2026-0748): de
    # eerste rondt via de webhook af, dus de opruim-except mag straks de marker NIET
    # wissen. Bewust vóór deze poging gelezen: alleen een AL bestaande betaling telt als
    # "levend", niet de betaling die create_pos_payment in deze poging zelf aanmaakt.
    # Een opzijgezette poging telt NIET als levend: de kassier heeft die verlaten, dus
    # de opruim-except mag de marker dan gewoon wissen en de UI moet 'm niet als
    # lopende pin terugkrijgen.
    existing_live: Payment | None = (
        order.payments.filter(
            method=POS_METHOD, status__in=("pending", "paid"), pos_set_aside_at__isnull=True
        )
        .order_by("-created_at")
        .first()
    )

    # Marker + optioneel bon-adres MOETEN vóór de betaling staan, net als de QR-flow:
    # de betaling kan (webhook) al ``paid`` worden voordat we hier terug zijn, en
    # ``finalize_kassa_pickup_after_payment`` rondt alleen af als de marker staat.
    if receipt_email:
        order.receipt_email = receipt_email
    set_kassa_settle_marker(
        order,
        True,
        via="kassa_pickup_pin_start",
        reason="Pinbetaling gestart tegen afhaal-order",
        actor=device.user,
        extra_update_fields=["receipt_email"],
    )

    try:
        payment = create_pos_payment(
            order=order,
            device=device,
            webhook_url=webhook_url,
            idempotency_key=idempotency_key,
            amount=_deel(outstanding, amount),
        )
    except Exception:
        # Een eerder betaald deel is geen lopende pin: dan is de fout gewoon de fout.
        if existing_live is not None and existing_live.status == "paid":
            existing_live = None
        if existing_live is not None:
            # Tweede start op een order met een AL levende POS-betaling: de eerste pin
            # loopt nog en rondt via de webhook af. De marker NIET wissen (dat sloopte
            # in KRS-2026-0748 de nog levende betaling) maar idempotent de bestaande
            # betaling teruggeven; de UI pollt ``pin_status`` op dezelfde order.
            logger.info(
                "kassa_pickup_pin_second_start_ignored",
                order_number=order.order_number,
                existing_payment=existing_live.pk,
            )
            terminal = device.selected_terminal
            return PickupPinResult(
                order=order,
                amount=existing_live.amount,
                terminal_label=terminal.label if terminal is not None else "",
            )
        # Vangnet-fout (geen gekozen terminal, geen eigen key, Mollie-fout): geen
        # betaling gestart -> de marker mag niet blijven slingeren (anders rondt een
        # latere, ongerelateerde betaling de order stil af).
        set_kassa_settle_marker(
            order,
            False,
            via="kassa_pickup_pin_start_cleanup",
            reason="Pinstart mislukte; marker teruggezet",
            actor=device.user,
        )
        raise

    terminal = device.selected_terminal
    terminal_label = terminal.label if terminal is not None else ""
    log_activity(
        tenant=tenant,
        actor=device.user,
        action="kassa_pickup_pin_started",
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or "",
        changes={"amount": str(payment.amount), "terminal": terminal_label},
    )
    return PickupPinResult(
        order=order,
        amount=payment.amount,
        terminal_label=terminal_label,
    )


def cancel_qr_for_pickup(*, tenant: Tenant, order_id: int) -> Order:
    """Breek een lopende afhaal-QR af (cashier kiest toch contant/pin of stopt).

    Anders dan de verkoop-QR wordt de ORDER NIET geannuleerd - het is een
    bestaande afhaal-order. We wissen alleen de marker, zodat een late webhook de
    order niet alsnog op afgehaald zet. Fail-closed: weigert als er al betaald is
    (het geld is binnen -> de order moet juist afgehaald worden, niet afgebroken).

    Geld-leidende grendel (niet ``payment_method``): staat er al iets binnen
    (``amount_paid > 0``) of is de order volledig voldaan (``outstanding_balance
    <= 0``), dan mag afbreken NIET - het geld is binnen, de order moet juist
    afgehaald worden. Zo dekt de grendel ook een via de pinterminal (pointofsale)
    betaalde cod-afhaal, die het oude ``is_paid`` miste en de grendel omzeilbaar liet.
    De geld-check en de marker-wis lopen onder lock in EEN transactie, zodat ze niet
    kunnen splitsen t.o.v. een gelijktijdige Mollie-webhook (die de order onder
    dezelfde rij-lock herleest).
    """
    order = _get_pickup_order(tenant, order_id)
    with transaction.atomic():
        # tenant-unscoped: order.pk komt uit _get_pickup_order(tenant, order_id), die for_tenant afdwingt.
        locked: Order = Order.objects.select_for_update().get(pk=order.pk)
        # Geld-leidend: een voldane bestelling breek je niet af. Een eerder betaald deel
        # (splitsen, vooruitbetaald met iets erbij) wel: de rest staat nog open.
        money_in = locked.outstanding_balance <= 0
        marker_was_set = locked.kassa_settle_on_payment
        amount_paid = locked.amount_paid
        if not money_in:
            if marker_was_set:
                set_kassa_settle_marker(
                    locked,
                    False,
                    via="kassa_pickup_qr_cancel",
                    reason="Afhaal-QR afgebroken door kassier",
                )
            # C1-vangnet: een eventueel nog openstaande pin-betaling lokaal opruimen.
            from payments.services_terminal import cancel_orphan_pos_payments

            cancel_orphan_pos_payments(locked)
    # Loggen + raisen BUITEN het atomaire blok: anders rolt de raise de audit-regel
    # mee terug. De marker-wis (hierboven) blijft wél binnen de lock, atomair t.o.v.
    # een gelijktijdige webhook.
    if money_in:
        if marker_was_set:
            # Anomalie: er wordt geprobeerd af te breken terwijl er al geld binnen is.
            # Vastleggen voor het support-snapshot (de marker overleeft, ongewijzigd).
            from core.services.activity_log import log_activity

            log_activity(
                tenant=tenant,
                actor=None,
                action="kassa_pickup_afbreken_geblokkeerd_geld_binnen",
                target_type="order",
                target_id=locked.pk,
                target_label=locked.order_number or "",
                changes={"amount_paid": str(amount_paid)},
            )
        raise PickupSettleError(gettext("Order is al betaald; afbreken kan niet."))
    return locked


def cancel_pin_for_pickup(*, tenant: Tenant, order_id: int) -> Order:
    """Breek een lopende afhaal-pinbetaling af ZONDER de afhaal-order te annuleren.

    Het pin-zusje van :func:`cancel_qr_for_pickup` en bewust anders dan
    ``cancel_pin_sale`` (dat een counter-verkoop-order op ``cancelled`` zet): een
    afhaal-order is een bestaande bestelling. Bij "terminal hangt" of "toch contant"
    moet de kassier de pinpoging kunnen stoppen zonder de bestelling te verliezen.

    Waarheids-contract (fail-closed, tenant-isolatie):
    - Geld-leidende grendel: is er al iets binnen (``amount_paid > 0``) of is de order
      volledig voldaan (``outstanding_balance <= 0``), dan weigert afbreken - het geld
      is binnen, de order moet juist afgehaald worden.
    - Zet de openstaande POS-``Payment`` opzij (``set_aside_pin_payment``): de betaling
      blijft ``pending`` zodat de webhook 'm alsnog kan afronden als er tegen de
      verwachting in toch geld binnenkomt, maar hij blokkeert geen volgende pin meer.
      Zonder Mollie-call, dus dit pad werkt ook als de terminal of Mollie niet
      reageert - anders dan bij de toonbankverkoop, waar de order op ``cancelled``
      gaat en de échte Mollie-status daarom eerst gelezen moet worden. Hier blijft de
      order gewoon staan, dus een betaling die alsnog binnenkomt landt goed.
    - Wist daarna de marker via de single-source setter, onder lock (atomair t.o.v. een
      gelijktijdige webhook). De ORDER blijft ``ready_pickup``.

    Raises:
        PickupSettleError: onbekende order of al betaald (geld binnen).
        PinSaleError: de betaling staat al op een eindstatus.
    """
    from core.services.activity_log import log_activity
    from kassa.services.pin_sale import set_aside_pin_payment

    order = _get_pickup_order(tenant, order_id)
    if order.outstanding_balance <= 0:
        raise PickupSettleError(gettext("Order is al betaald; afbreken kan niet."))

    set_aside_pin_payment(tenant=tenant, order_id=order.pk)

    # Wis de marker onder lock (atomair t.o.v. een gelijktijdige webhook); de order
    # blijft staan. Herbevestig de geld-grendel onder lock (een webhook kan de betaling
    # net hebben afgerond tussen de check en nu).
    with transaction.atomic():
        # tenant-unscoped: order.pk komt uit _get_pickup_order(tenant, order_id), die for_tenant afdwingt.
        locked: Order = Order.objects.select_for_update().get(pk=order.pk)
        if locked.outstanding_balance <= 0:
            raise PickupSettleError(gettext("Order is al betaald; afbreken kan niet."))
        if locked.kassa_settle_on_payment:
            set_kassa_settle_marker(
                locked,
                False,
                via="kassa_pickup_pin_cancel",
                reason="Afhaal-pinbetaling afgebroken door kassier",
            )

    log_activity(
        tenant=tenant,
        actor=None,
        action="kassa_pickup_pin_afgebroken",
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or "",
    )
    return order
