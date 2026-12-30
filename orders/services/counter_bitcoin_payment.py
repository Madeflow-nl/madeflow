"""Bitcoin-betaling aan de toonbank, via Lightning (kassa-counter).

Dunne betaal-helft bovenop de methode-onafhankelijke kern in
:pymod:`orders.services.counter_order`: die maakt de onbetaalde counter-Order,
hier komt de BTCPay-invoice erbij en de Lightning-betaalcode eruit. Spiegelbeeld
van :pymod:`orders.services.counter_qr_payment` (Mollie), zodat beide paden
dezelfde ordervorming delen.

Waarheids-contract:

- Maakt een **counter-Order** (``fulfilment_type="counter"``,
  ``payment_method="bitcoin"``) die NIET betaald is, plus een BTCPay-invoice, en
  geeft de Lightning-betaalcode terug: een ``lightning:lnbc...``-URI die de klant
  rechtstreeks met zijn wallet scant. De order wordt pas op ``paid`` +
  ``completed`` gezet door de BTCPay-webhook (zie
  ``_settle_order_after_payment``) - hier NOOIT op betaald zetten.
- **Idempotent** op ``idempotency_key``: een tweede aanroep met dezelfde key
  hergebruikt de bestaande order en de eerder verkregen betaalcode (geen tweede
  order, geen tweede invoice op de node).
- **Fail-closed**: ``create_counter_order`` weigert lege regels, een onbekende
  prijs-categorie en een te hoog vrij bedrag; ``BtcpayService`` weigert een
  tenant zonder complete koppeling en een node die niet antwoordt. Er ontstaat
  dan geen order met een half-afgemaakte betaling.
- **Lightning, geen on-chain.** Aan de toonbank kan niemand tien minuten op een
  bevestiging wachten, dus de kassa toont uitsluitend de Lightning-code. De
  on-chain-tak van de invoice blijft technisch bestaan maar wordt niet getoond.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID

from orders.services.counter_order import (
    create_counter_order,
    finalize_zero_amount_counter_order,
    find_existing_counter_order,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from decimal import Decimal

    from core.models import Tenant
    from orders.models import Order
    from orders.services.losse_bon import LosseBon
    from promotions.services.redemption import PromoRedemptionInput

#: Sleutel waaronder de betaalcode in ``Payment.metadata`` bewaard wordt, zodat
#: de idempotente tak hem kan teruggeven zonder de node opnieuw te bevragen.
#: Publiek: het afhaal-pad in ``kassa.services.bitcoin_sale`` leest dezelfde sleutel.
PAYMENT_LINK_KEY = "lightning_payment_link"

#: Koers (EUR per BTC) die BTCPay voor deze invoice hanteerde. Alleen hier te
#: zien, niet in de invoice zelf, dus we bewaren 'm meteen: de
#: ontvangstruimte-waarschuwing rekent er de resterende ruimte mee om.
RATE_KEY = "btc_rate_eur"


@dataclass
class CounterBitcoinPayment:
    order: Order
    payment_link: str
    created: bool


def start_counter_bitcoin_payment(
    *,
    tenant: Tenant,
    lines: list[dict[str, Any]],
    idempotency_key: UUID,
    redirect_url: str,
    receipt_email: str = "",
    price_category_slug: str = "retail",
    free_amount_cap: Decimal | None = None,
    losse_bon: LosseBon | None = None,
    promo: PromoRedemptionInput | None = None,
    na_aanmaken: Callable[[Order], object] | None = None,
) -> CounterBitcoinPayment:
    """Start een bitcoin-toonbankbetaling. Zie de module-docstring voor het contract."""
    from payments.services_btcpay import BtcpayService

    # audit: geen gebruikersactie - hier wordt de betaling alleen gestart; de
    # afgeronde verkoop wordt gelogd in finalize_counter_order_after_payment (webhook).

    existing = find_existing_counter_order(tenant=tenant, idempotency_key=idempotency_key)
    if existing is not None:
        pay = existing.payments.order_by("-created_at").first()
        link = str((pay.metadata or {}).get(PAYMENT_LINK_KEY, "")) if pay else ""
        return CounterBitcoinPayment(order=existing, payment_link=link, created=False)

    order = create_counter_order(
        tenant=tenant,
        lines=lines,
        idempotency_key=idempotency_key,
        payment_method="bitcoin",
        receipt_email=receipt_email,
        price_category_slug=price_category_slug,
        free_amount_cap=free_amount_cap,
        losse_bon=losse_bon,
        promo=promo,
        na_aanmaken=na_aanmaken,
    )

    if order.total is not None and order.total <= 0:
        # EUR 0-order: geen invoice (BTCPay weigert een bedrag van nul), direct
        # afronden. Geen betaalcode, want er valt niets te scannen.
        finalize_zero_amount_counter_order(order)
        return CounterBitcoinPayment(order=order, payment_link="", created=True)

    # Node-calls buiten een transactie: geen DB-lock vasthouden tijdens HTTP.
    service = BtcpayService(tenant)
    payment, _checkout_url = service.create_invoice(order, redirect_url=redirect_url)
    payment_link, rate = service.lightning_payment_details(str(payment.btcpay_invoice_id))

    extra: dict[str, Any] = {PAYMENT_LINK_KEY: payment_link}
    if rate is not None:
        extra[RATE_KEY] = str(rate)
    payment.metadata = {**(payment.metadata or {}), **extra}
    payment.save(update_fields=["metadata", "updated_at"])

    return CounterBitcoinPayment(order=order, payment_link=payment_link, created=True)
