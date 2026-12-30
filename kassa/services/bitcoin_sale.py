"""Bitcoin-betaling aan de toonbank: de kassa-schil (kassa-wrapper).

Dunne laag om :pyfunc:`orders.services.counter_bitcoin_payment.start_counter_bitcoin_payment`,
naar het model van ``kassa.services.checkout.start_qr_sale``: de primitive doet
de order en de BTCPay-invoice, hier komt alleen het kassa-extraatje bij, de
QR-data-URI voor het medewerker-scherm. Eigen module en niet aangebouwd aan
``checkout.py``, zoals ``pin_sale.py`` dat ook per betaalpad doet.

Het per-tenant plafond voor een vrij bedrag gaat mee uit dezelfde bron als het
contant-, pin- en QR-pad: bitcoin is geen achterdeur om dat plafond heen.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID

from django.utils.translation import gettext

from kassa.models import KassaSettings
from kassa.services.checkout import _qr_data_uri, effective_free_amount_cap
from kassa.services.kassa_korting import KassaKorting, apply_kassa_korting, prepare_kassa_korting
from orders.services.counter_bitcoin_payment import (
    PAYMENT_LINK_KEY,
    RATE_KEY,
    start_counter_bitcoin_payment,
)

if TYPE_CHECKING:
    from decimal import Decimal

    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

    from core.models import Tenant
    from orders.models import Order
    from orders.services.losse_bon import LosseBon
    from payments.models import Payment


@dataclass
class BitcoinStartResult:
    order: Order
    payment_link: str
    qr_data_uri: str
    created: bool


def start_bitcoin_sale(
    *,
    tenant: Tenant,
    lines: list[dict[str, Any]],
    idempotency_key: UUID,
    redirect_url: str,
    receipt_email: str = "",
    price_category_slug: str = "retail",
    losse_bon: LosseBon | None = None,
    korting: KassaKorting | None = None,
    actor: AbstractBaseUser | AnonymousUser | None = None,
) -> BitcoinStartResult:
    """Start een bitcoin-toonbankbetaling en geef de QR erbij.

    De QR bevat de Lightning-betaalcode zelf (``lightning:lnbc...``), niet een
    link naar een betaalpagina: de klant scant met zijn eigen wallet en is klaar
    in één handeling. Bij een EUR 0-order is er geen code en dus geen QR; de
    verkoop is dan al afgerond.
    """
    cap = effective_free_amount_cap(KassaSettings.objects.filter(tenant=tenant).first())
    # Sats-codes gelden hier: de betaalmethode is bitcoin.
    # Herhaalde start (zelfde key): de bestaande order geldt, de code niet opnieuw toetsen.
    from orders.models import Order

    bestaat = Order.objects.for_tenant(tenant).filter(idempotency_key=idempotency_key).exists()
    voorbereid = prepare_kassa_korting(
        tenant, None if bestaat else korting, payment_method="bitcoin"
    )
    result = start_counter_bitcoin_payment(
        tenant=tenant,
        lines=lines,
        idempotency_key=idempotency_key,
        redirect_url=redirect_url,
        receipt_email=receipt_email,
        price_category_slug=price_category_slug,
        free_amount_cap=cap,
        losse_bon=losse_bon,
        promo=voorbereid.promo,
        na_aanmaken=lambda order: apply_kassa_korting(order, voorbereid, user=actor),
    )
    return BitcoinStartResult(
        order=result.order,
        payment_link=result.payment_link,
        qr_data_uri=_qr_data_uri(result.payment_link),
        created=result.created,
    )


@dataclass
class BitcoinPickupResult:
    order: Order
    payment_link: str
    qr_data_uri: str
    created: bool


def start_bitcoin_for_pickup(
    *,
    tenant: Tenant,
    order_id: int,
    redirect_url: str,
    receipt_email: str = "",
    expected_total: Decimal | None = None,
    amount: Decimal | None = None,
) -> BitcoinPickupResult:
    """Start een bitcoin-betaling tegen een bestaande, nog onbetaalde afhaal-order.

    Spiegelbeeld van ``kassa.services.pickup.start_qr_for_pickup``, met dezelfde
    grendels. Drie dingen die dit pad eigen maakt tegenover de toonbankverkoop:

    - **Het openstaande saldo, niet het ordertotaal.** Bij een deels
      vooruitbetaalde order (online betaald, aan de balie een upsell erbij)
      betaalt de klant alleen het verschil. Met het ordertotaal zou hij het hele
      bedrag nog een keer betalen.
    - **De marker ``kassa_settle_on_payment``**, zodat de BTCPay-webhook de order
      op ``completed`` (afgehaald) zet in plaats van terug naar ``processing``.
    - **De ``expected_total``-guard**: is de order gewijzigd sinds het scherm
      laadde, dan weigeren we in plaats van stil het oude bedrag af te rekenen.

    Fail-closed: een al betaalde of afgeronde order wordt geweigerd. Idempotent op
    een lopende bitcoin-betaling (dubbelklik geeft dezelfde code). Afbreken loopt
    via ``cancel_qr_for_pickup``, die methode-neutraal is.
    """
    # audit: geen gebruikersactie - de markerwissel wordt gelogd door
    # set_kassa_settle_marker, de afgeronde afhaal door de webhook (log_kassa_sale).
    from kassa.services.pickup import (
        PickupSettleError,
        _deel,
        _finalize_zero_amount_pickup,
        _get_pickup_order,
    )
    from orders.services.kassa_settle_marker import set_kassa_settle_marker
    from payments.services_btcpay import BtcpayService

    order = _get_pickup_order(tenant, order_id)

    if order.total is not None and order.total <= 0:
        # EUR 0-order: geen invoice (BTCPay weigert nul), direct afronden. Vóór de
        # saldo-guard, die een gratis order anders als "al betaald" zou lezen.
        zero = _finalize_zero_amount_pickup(order, redirect_url, receipt_email)
        return BitcoinPickupResult(
            order=zero.order, payment_link="", qr_data_uri="", created=zero.created
        )

    outstanding = order.outstanding_balance
    if outstanding <= 0 or order.status in ("completed", "cancelled"):
        raise PickupSettleError(gettext("Order is al betaald of afgerond."))
    if expected_total is not None and expected_total != order.total:
        raise PickupSettleError(
            gettext("Order is gewijzigd sinds het scherm laadde. Ververs en probeer opnieuw.")
        )

    # Idempotent: hergebruik een lopende bitcoin-betaling (dubbelklik).
    existing: Payment | None = (
        order.payments.filter(status="pending", btcpay_invoice_id__isnull=False)
        .order_by("-created_at")
        .first()
    )
    bedrag = _deel(outstanding, amount)
    if existing is not None and existing.amount == bedrag:
        link = str((existing.metadata or {}).get(PAYMENT_LINK_KEY, ""))
        return BitcoinPickupResult(
            order=order, payment_link=link, qr_data_uri=_qr_data_uri(link), created=False
        )

    # Marker + optioneel bon-adres vóór de betaling (de webhook leest ze later).
    if receipt_email:
        order.receipt_email = receipt_email
    set_kassa_settle_marker(
        order,
        True,
        via="kassa_pickup_bitcoin_start",
        reason="Bitcoin-betaling gestart tegen afhaal-order",
        extra_update_fields=["receipt_email"],
    )

    # Node-calls buiten een transactie; reken het OPENSTAAND SALDO af.
    service = BtcpayService(tenant)
    payment, _checkout_url = service.create_invoice(order, redirect_url=redirect_url, amount=bedrag)
    payment_link, rate = service.lightning_payment_details(str(payment.btcpay_invoice_id))
    extra: dict[str, Any] = {PAYMENT_LINK_KEY: payment_link}
    if rate is not None:
        extra[RATE_KEY] = str(rate)
    payment.metadata = {**(payment.metadata or {}), **extra}
    payment.save(update_fields=["metadata", "updated_at"])

    return BitcoinPickupResult(
        order=order,
        payment_link=payment_link,
        qr_data_uri=_qr_data_uri(payment_link),
        created=True,
    )
