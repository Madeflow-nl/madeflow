"""Counter-payment service: leg een contant/pin-betaling vast aan de toonbank.

De kassa (kassa.<tenant>) en straks de afhaal-afrekenen-flow (COMMIT_6) leggen
hiermee een betaling vast: een Payment-record (``mollie_payment_id`` leeg) PLUS
``order.payment_method`` op het echte instrument (contant/pin), zodat de
dagomzet-aggregatie de split bereikt (zie REVENUE_PAYMENT_METHODS).

Fail-closed business-rule (bedrag == ordertotaal, geldige methode) als vangnet
voor callers die de serializer-buitendeur overslaan (ADR-0002 regel 2). De
grootboek-mapping/doorboeking blijft het aparte spoor
(``PLAN_DAGOMZET_BOEKINGSFIX.md``); deze service legt alleen vast.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext

from core.constants import COUNTER_PAYMENT_METHODS
from orders.services.bijbetaling_boeking import boek_bijbetaling
from payments.models import Payment
from promotions.services.policy import SATS_ORDER_BITCOIN_ONLY

__all__ = [
    "SATS_ORDER_BITCOIN_ONLY",
    "CounterPaymentError",
    "record_counter_delta_payment",
    "record_counter_payment",
    "record_counter_split_payment",
]

if TYPE_CHECKING:
    from decimal import Decimal

    from orders.models import Order


class CounterPaymentError(Exception):
    """Business-rule-overtreding bij het vastleggen van een contant/pin-betaling."""


def _refuse_sats_order(locked: Order) -> None:
    """Vangnet onder de lock: een sats-korting zonder bitcoinbetaling nooit contant/pin innen."""
    from promotions.services.policy import SatsOrderBitcoinOnly, refuse_non_bitcoin_payment

    try:
        refuse_non_bitcoin_payment(locked)
    except SatsOrderBitcoinOnly as exc:
        raise CounterPaymentError(str(exc)) from exc


def record_counter_payment(*, order: Order, method: str, amount: Decimal) -> Payment:
    """Leg een contant/pin-betaling vast op ``order`` en zet de order betaald.

    Fail-closed: ``method`` moet in :data:`COUNTER_PAYMENT_METHODS` zitten en
    ``amount`` moet exact het (gelockte) ordertotaal zijn. Idempotent: een
    bestaande paid counter-Payment op dezelfde order+methode wordt hergebruikt,
    zodat een dubbelklik geen tweede record maakt.

    Raises:
        CounterPaymentError: bij ongeldige methode of afwijkend bedrag.
    """
    if method not in COUNTER_PAYMENT_METHODS:
        raise CounterPaymentError(
            gettext("Ongeldige kassa-betaalmethode: %(methode)s.") % {"methode": repr(method)}
        )

    from orders.models import Order as OrderModel

    with transaction.atomic():
        # Lock de order zodat gelijktijdige registraties serialiseren
        # (idempotentie onder concurrency, niet alleen sequentiële dubbelklik).
        locked = OrderModel.objects.select_for_update().get(pk=order.pk)
        _refuse_sats_order(locked)

        if amount != locked.total:
            raise CounterPaymentError(
                gettext("Bedrag %(bedrag)s wijkt af van ordertotaal %(totaal)s.")
                % {"bedrag": amount, "totaal": locked.total}
            )

        existing: Payment | None = locked.payments.filter(
            method=method,
            status="paid",
            mollie_payment_id__isnull=True,
        ).first()
        if existing is not None:
            if locked.payment_method != method:
                locked.payment_method = method
                locked.save(update_fields=["payment_method", "updated_at"])
            return existing

        payment: Payment = Payment.objects.create(
            order=locked,
            method=method,
            amount=amount,
            status="paid",
            paid_at=timezone.now(),
        )
        boek_bijbetaling(locked, payment)
        locked.payment_method = method
        locked.save(update_fields=["payment_method", "updated_at"])
        return payment


def record_counter_delta_payment(*, order: Order, method: str, amount: Decimal) -> Payment:
    """Leg een RESTBEDRAG-betaling (contant/pin) vast op een al (deels) betaalde order.

    Voor de kassa-afhaal-upsell: een Mollie-vooruitbetaalde order krijgt extra
    artikelen en de klant rekent het verschil aan de balie af. Twee verschillen
    met :func:`record_counter_payment`:

    - ``amount`` is het OPENSTAAND SALDO (een deelbedrag), niet het volledige
      ordertotaal.
    - ``order.payment_method`` wordt NIET overschreven (blijft bv. ``mollie``),
      zodat de oorspronkelijke betaalwijze van de order bewaard blijft.

    Fail-closed onder lock: geldige methode en ``amount`` exact gelijk aan het
    actuele openstaand saldo (geen 0-, onder- of overbetaling). Idempotentie loopt
    via de aanroeper: ``settle_pickup`` zet de order in dezelfde handeling op
    ``completed`` en weigert een tweede settle.

    Raises:
        CounterPaymentError: ongeldige methode, geen openstaand saldo, of een
            bedrag dat afwijkt van het saldo.
    """
    if method not in COUNTER_PAYMENT_METHODS:
        raise CounterPaymentError(
            gettext("Ongeldige kassa-betaalmethode: %(methode)s.") % {"methode": repr(method)}
        )

    from orders.models import Order as OrderModel

    with transaction.atomic():
        locked = OrderModel.objects.select_for_update().get(pk=order.pk)
        _refuse_sats_order(locked)
        outstanding = locked.outstanding_balance
        if outstanding <= 0:
            raise CounterPaymentError(gettext("Geen openstaand saldo om af te rekenen."))
        if amount != outstanding:
            raise CounterPaymentError(
                gettext("Bedrag %(bedrag)s wijkt af van het openstaand saldo %(saldo)s.")
                % {"bedrag": amount, "saldo": outstanding}
            )
        delta: Payment = Payment.objects.create(
            order=locked,
            method=method,
            amount=amount,
            status="paid",
            paid_at=timezone.now(),
        )
        boek_bijbetaling(locked, delta)
        return delta


def record_counter_split_payment(*, order: Order, method: str, amount: Decimal) -> Payment:
    """Leg een DEELBETALING vast: een van de gasten betaalt zijn stuk.

    Voor het splitsen van een rekening aan tafel. Anders dan
    :func:`record_counter_delta_payment` (die exact het hele saldo eist) mag dit
    elk bedrag zijn tussen een cent en het openstaand saldo.

    ``order.payment_method`` blijft ongemoeid zolang er nog iets openstaat. Dat is
    bewust: ``Order.is_paid`` is methode-leidend, dus zou de order al als betaald
    lezen terwijl er nog geld moet komen. Pas de betaling die het saldo op nul
    brengt zet de methode, en dan klopt de dagomzet ook.

    Fail-closed onder lock: geldige methode, saldo groter dan nul, bedrag boven
    nul en niet hoger dan het saldo. Gemengd betalen mag: de dagomzet verdeelt per
    betaling (``_verdeel_over_betalingen``), dus elk deel boekt op zijn eigen methode.

    Raises:
        CounterPaymentError: ongeldige methode, niets meer open, of een bedrag van
            nul of hoger dan het saldo.
    """
    if method not in COUNTER_PAYMENT_METHODS:
        raise CounterPaymentError(
            gettext("Ongeldige kassa-betaalmethode: %(methode)s.") % {"methode": repr(method)}
        )

    from orders.models import Order as OrderModel

    with transaction.atomic():
        locked = OrderModel.objects.select_for_update().get(pk=order.pk)
        _refuse_sats_order(locked)
        outstanding = locked.outstanding_balance
        if outstanding <= 0:
            raise CounterPaymentError(gettext("Geen openstaand saldo om af te rekenen."))
        if amount <= 0:
            raise CounterPaymentError(gettext("Een deelbetaling moet groter dan nul zijn."))
        if amount > outstanding:
            raise CounterPaymentError(
                gettext("Bedrag %(bedrag)s is meer dan het openstaand saldo %(saldo)s.")
                % {"bedrag": amount, "saldo": outstanding}
            )

        payment: Payment = Payment.objects.create(
            order=locked,
            method=method,
            amount=amount,
            status="paid",
            paid_at=timezone.now(),
        )
        boek_bijbetaling(locked, payment)
        # Laatste deel: nu pas is de bestelling betaald, dus nu pas de methode.
        if locked.outstanding_balance <= 0:
            locked.payment_method = method
            locked.save(update_fields=["payment_method", "updated_at"])
        return payment
