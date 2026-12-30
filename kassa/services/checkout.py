"""Kassa-afrekenen: maak een counter-order, leg de betaling vast, mail de bon.

Hergebruikt de bestaande bouwstenen (geen duplicatie):
- ``create_order(... fulfilment_type="counter", created_via=KASSA ...)``
- ``record_counter_payment`` (COMMIT_3, fail-closed + idempotent)
- ``orders.services.receipt.enqueue_receipt`` (kanaal-onafhankelijke bon via de queue)

De counter-order doorloopt na betaling ``pending -> processing -> completed``
(de pending->processing-guard slaagt omdat er een paid Payment is). Idempotent:
een tweede submit met dezelfde ``idempotency_key`` hergebruikt de bestaande
order en stuurt geen tweede bon.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import UUID

from django.db import transaction
from django.utils.translation import gettext

from accounts.utils import account_for_customer
from customers.services import get_or_create_counter_customer
from kassa.models import KassaSettings
from kassa.services import kassaprint
from kassa.services.kaslade_betaling import leg_la_vast
from kassa.services.kassa_korting import (
    KassaKorting,
    apply_kassa_korting,
    met_klantmail,
    prepare_kassa_korting,
)
from kassa.services.offline_kassa import (
    controleer_offline_tijdstip,
    offline_notitie,
    zet_offline_tijdstip,
)
from kassa.services.verkoper import markeer_verkoper
from orders.models import Order, OrderCreatedVia
from orders.services.audit import log_kassa_sale
from orders.services.counter_qr_payment import start_counter_qr_payment
from orders.services.line_input import line_input_from_payload
from orders.services.losse_bon import LosseBon
from orders.services.order_create import create_order
from orders.services.order_status import OrderStatusService
from orders.services.receipt import enqueue_receipt
from payments.counter_payment_service import record_counter_payment
from vouchers.services.sale_guard import refuse_offline_voucher_sale, refuse_voucher_for_later

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

    from core.models import Tenant
    from kassa.models import KassaTrustedDevice
    from payments.models import Payment

# Anti-vingerfout-plafond voor een vrij bedrag aan de kassa (B2C-toonbank).
# Module-default; per tenant overschrijfbaar via KassaSettings.max_free_amount
# (COMMIT_10). De kassa is nooit ongelimiteerd: een lege instelling valt op deze
# default terug.
DEFAULT_KASSA_FREE_AMOUNT_CAP = Decimal("250.00")


def effective_free_amount_cap(settings_obj: KassaSettings | None) -> Decimal:
    """Het geldende kassa-plafond voor een vrij bedrag.

    De per-tenant instelling (`KassaSettings.max_free_amount`) wint; ontbreekt
    die (geen rij of leeg veld), dan geldt de module-default. Single source voor
    zowel de server-afdwinging (checkout) als de client-feed (kassa_landing).
    """
    cap = settings_obj.max_free_amount if settings_obj is not None else None
    return cap if cap is not None else DEFAULT_KASSA_FREE_AMOUNT_CAP


@dataclass
class CheckoutResult:
    order: Order
    payment: Payment
    created: bool
    receipt_sent: bool


def checkout_counter_sale(
    *,
    tenant: Tenant,
    lines: list[dict[str, Any]],
    method: str,
    idempotency_key: UUID,
    receipt_email: str = "",
    price_category_slug: str = "retail",
    actor: AbstractBaseUser | AnonymousUser | None = None,
    losse_bon: LosseBon | None = None,
    offline_afgerekend_op: datetime | None = None,
    korting: KassaKorting | None = None,
    apparaat: KassaTrustedDevice | None = None,
) -> CheckoutResult:
    """Reken een toonbankverkoop af. Zie module-docstring voor de flow.

    `actor` = de kassamedewerker (voor de vrije-verkoop-audit in de service).
    `losse_bon` = extra's bij een afhaalorder: de order komt op naam van die klant,
    tegen diens prijs (``orders.services.losse_bon``); zonder = toonbankklant.
    `korting` = handmatig of een actiecode (``kassa.services.kassa_korting``); een
    offline verkoop mag alleen een handmatige korting hebben.
    """
    # Idempotentie (dubbelklik): bestaande order met deze key -> hergebruik.
    # Een offline verkoop die toch al binnen was (antwoord kwijt) valt hier ook onder.
    existing = Order.objects.for_tenant(tenant).filter(idempotency_key=idempotency_key).first()
    if existing is not None:
        payment = record_counter_payment(order=existing, method=method, amount=existing.total)
        leg_la_vast(existing, apparaat)
        return CheckoutResult(order=existing, payment=payment, created=False, receipt_sent=False)

    # Vangnet (ADR-0002): een offline verkoop alleen met gate aan en binnen het venster.
    if offline_afgerekend_op is not None:
        controleer_offline_tijdstip(tenant, offline_afgerekend_op)

    # Per-tenant plafond voor een vrij bedrag (fallback = module-default).
    cap = effective_free_amount_cap(KassaSettings.objects.filter(tenant=tenant).first())
    line_inputs = [
        line_input_from_payload(
            line, amount_cap=cap, momentopname=offline_afgerekend_op is not None
        )
        for line in lines
    ]
    voorbereid = prepare_kassa_korting(
        tenant, korting, payment_method=method, offline=offline_afgerekend_op is not None
    )

    with transaction.atomic():
        order, _token = create_order(
            customer=losse_bon.customer if losse_bon else get_or_create_counter_customer(tenant),
            account=losse_bon.account if losse_bon else None,
            lines=line_inputs,
            fulfilment_type="counter",
            payment_method=method,
            tenant=tenant,
            price_category_slug=losse_bon.price_category_slug if losse_bon else price_category_slug,
            notes=losse_bon.notes if losse_bon else "",
            created_via=OrderCreatedVia.KASSA,
            idempotency_key=str(idempotency_key),
            actor=actor,
            promo=voorbereid.promo,
        )
        if offline_afgerekend_op is not None and tenant.gift_vouchers_enabled:
            refuse_offline_voucher_sale(order)  # zonder verbinding geen code
        apply_kassa_korting(order, voorbereid, user=actor)
        markeer_verkoper(order, actor, apparaat)
        if receipt_email:
            order.receipt_email = receipt_email
            order.save(update_fields=["receipt_email", "updated_at"])
        if offline_afgerekend_op is not None:
            notitie = offline_notitie(offline_afgerekend_op, method)
            order.notes = f"{order.notes}\n{notitie}".strip()
            order.save(update_fields=["notes", "updated_at"])
        payment = record_counter_payment(order=order, method=method, amount=order.total)
        leg_la_vast(order, apparaat)
        # Toonbankverkoop is meteen klaar: pending -> processing (guard slaagt:
        # paid payment) -> completed. skip_auto_invoice: een bon, geen factuur.
        status_service = OrderStatusService()
        status_service.transition(
            order, "processing", via="system", skip_auto_invoice=True, reason="Kassa-afrekenen"
        )
        status_service.transition(order, "completed", via="system", reason="Kassa-afrekenen")
        if offline_afgerekend_op is not None:
            zet_offline_tijdstip(order, payment, offline_afgerekend_op)
        log_kassa_sale(
            order,
            total=order.total,
            payment_method=method,
            extra_bij=losse_bon.extra_bij if losse_bon else "",
        )

    # Bon via de queue (garantie + dead-letter); `receipt_sent` = geaccepteerd,
    # de klant ontvangt 'm in de mailbox. Alleen bij een verse verkoop met adres.
    receipt_sent = enqueue_receipt(order, receipt_email) if receipt_email else False
    if offline_afgerekend_op is None:  # een offline verkoop is al lang de deur uit
        kassaprint.na_afrekenen(
            tenant=tenant, order=order, contant=method == "contant", actor=actor, apparaat=apparaat
        )
    return CheckoutResult(order=order, payment=payment, created=True, receipt_sent=receipt_sent)


@dataclass
class QrStartResult:
    order: Order
    checkout_url: str
    qr_data_uri: str
    created: bool


def _qr_data_uri(url: str) -> str:
    """Maak een schaalbare SVG-QR als data:-URI (CSP-veilig via img-src data:)."""
    if not url:
        return ""
    import segno

    return str(segno.make(url, error="m").svg_data_uri(scale=1, border=2))


def start_qr_sale(
    *,
    tenant: Tenant,
    lines: list[dict[str, Any]],
    idempotency_key: UUID,
    redirect_url: str,
    webhook_url: str,
    receipt_email: str = "",
    price_category_slug: str = "retail",
    losse_bon: LosseBon | None = None,
    korting: KassaKorting | None = None,
    actor: AbstractBaseUser | AnonymousUser | None = None,
    toestel: KassaTrustedDevice | None = None,
) -> QrStartResult:
    """Start een QR-betaling aan de toonbank (kassa-wrapper).

    Dunne wrapper om de gedeelde primitive
    :pyfunc:`orders.services.counter_qr_payment.start_counter_qr_payment`: die
    maakt de onbetaalde counter-order + Mollie-payment en is idempotent op
    ``idempotency_key``. Deze wrapper voegt alleen het kassa-extraatje toe - de
    QR-data-URI voor het medewerker-scherm. Signatuur + ``QrStartResult``
    blijven ongewijzigd zodat de kassa-callers niets merken.

    Het per-tenant plafond voor een vrij bedrag gaat mee, uit dezelfde bron als
    het contant- en pin-pad: QR is geen achterdeur om het plafond te omzeilen.
    """
    cap = effective_free_amount_cap(KassaSettings.objects.filter(tenant=tenant).first())
    # Herhaalde start (zelfde key): de bestaande order geldt, de code niet opnieuw toetsen.
    bestaat = Order.objects.for_tenant(tenant).filter(idempotency_key=idempotency_key).exists()
    voorbereid = prepare_kassa_korting(
        tenant, None if bestaat else korting, payment_method="mollie"
    )

    def na_aanmaken(order: Order) -> None:
        apply_kassa_korting(order, voorbereid, user=actor)
        markeer_verkoper(order, actor, toestel)

    result = start_counter_qr_payment(
        tenant=tenant,
        lines=lines,
        idempotency_key=idempotency_key,
        redirect_url=redirect_url,
        webhook_url=webhook_url,
        receipt_email=receipt_email,
        price_category_slug=price_category_slug,
        free_amount_cap=cap,
        losse_bon=losse_bon,
        promo=voorbereid.promo,
        na_aanmaken=na_aanmaken,
    )
    return QrStartResult(
        order=result.order,
        checkout_url=result.checkout_url,
        qr_data_uri=_qr_data_uri(result.checkout_url),
        created=result.created,
    )


class QrCancelError(Exception):
    """Een QR-order kan niet geannuleerd worden (bv. al betaald)."""


def cancel_qr_sale(*, tenant: Tenant, order_id: int) -> Order:
    """Annuleer een onbetaalde QR-order (cashier klikt weg vóór betaling).

    Fail-closed: weigert als er al een betaalde Payment hangt (dan is het geld
    binnen; nooit een betaalde verkoop annuleren). Tenant-scoped via caller.
    """
    order: Order | None = Order.objects.for_tenant(tenant).filter(pk=order_id).first()
    if order is None:
        raise QrCancelError(gettext("Onbekende order."))
    if order.payments.filter(status="paid").exists() or order.status == "completed":
        raise QrCancelError(gettext("Order is al betaald en kan niet geannuleerd worden."))

    from orders.services.order_status import InvalidTransitionError, OrderStatusService

    try:
        OrderStatusService().transition(
            order, "cancelled", via="system", reason="Kassa QR-betaling geannuleerd"
        )
    except InvalidTransitionError as exc:
        raise QrCancelError(gettext("Order kan niet geannuleerd worden.")) from exc
    return order


def qr_sale_state(order: Order) -> str:
    """Status voor de UI-poll: 'paid' | 'part_paid' | 'failed' | 'waiting' | 'unconfirmed'.

    'part_paid' = de laatste betaling is binnen, maar er staat nog een rest open (tafel).

    'unconfirmed' = de laatste poging is een pin waarvan de aanbieder de uitkomst zelf
    niet weet (``pos_needs_human_at``). De kassa wacht er niet langer op en rekent hem
    niet als betaald; de eigenaar handelt hem af. Een nieuwe poging daarna is leidend.

    Read-only; de echte afronding doet de webhook. 'paid' = de order is via de
    webhook afgerond (completed).

    Twee betaalwijzen laten de ORDER bewust doorleven terwijl hun betaling al dood
    is; daar zegt de orderstatus dus niets meer. Voor beide telt de LAATSTE betaling
    mee, en alleen de laatste: is er daarna een nieuwe poging gestart (andere methode,
    tweede pin), dan is die leidend en mag een oude dode betaling geen "mislukt" tonen.

    - Bitcoin: bij een verlopen of ongeldige BTCPay-invoice blijft de order op
      ``pending`` zodat een webshop-klant later opnieuw kan betalen (zie
      ``process_btcpay_invoice``); alleen de Payment gaat naar ``expired``.
    - Een lopende TAFEL: ``open_table`` maakt de order op ``processing``, en van
      daaruit bestaat de overgang naar ``failed`` niet, dus ook een gewone
      Mollie-QR kan de order daar niet op zetten. Voor een tafel telt daarom elke
      dode laatste betaling als mislukt, ongeacht de weg.
    - Pin op de terminal bij een AFHAAL-order: die order blijft ``ready_pickup``, want
      de bestelling moet behouden blijven. De webhook kan die status niet naar
      ``failed`` transitioneren, en een verlopen pinopdracht wordt door
      ``check_pending_payments`` op ``expired`` gezet. Zonder deze tak blijft het
      afhaalscherm "wachten" tonen terwijl er niets meer komt.

    Een gewone Mollie-betaling kent dit probleem niet: die zet de order zelf op failed.
    """
    from payments.services_btcpay import BITCOIN_METHOD
    from payments.services_terminal import POS_METHOD

    if order.status == "completed":
        return "paid"
    if order.status in ("cancelled", "failed", "refunded"):
        return "failed"
    dood = ("expired", "failed", "cancelled")
    laatste = (
        order.payments.order_by("-created_at")
        .only("method", "status", "pos_needs_human_at")
        .first()
    )
    if (
        laatste is not None
        and laatste.status == "pending"
        and laatste.method == POS_METHOD
        and laatste.pos_needs_human_at is not None
    ):
        return "unconfirmed"
    if (
        (order.at_open_table or order.fulfilment_type == "pickup")
        and laatste is not None
        and laatste.status == "paid"
        and order.outstanding_balance > 0
    ):
        return "part_paid"
    if laatste is None or laatste.status not in dood:
        return "waiting"
    # Een lopende tafel kan zichzelf niet op failed zetten: open_table maakt de
    # order op ``processing``, en die overgang bestaat niet. Bovendien krijgt een
    # Mollie-betaling zijn ``method`` pas in de paid-tak van de webhook, dus een
    # verlopen QR heeft een lege methode. Elke dode betaling is hier dus het
    # einde van die poging, ongeacht de weg; zonder deze tak bleef het
    # tafelpaneel eeuwig "wachten op betaling" tonen.
    if order.at_open_table:
        return "failed"
    if laatste.method in (BITCOIN_METHOD, POS_METHOD):
        return "failed"
    return "waiting"


@dataclass
class PlaceOrderResult:
    order: Order
    created: bool


def place_order_for_later(
    *,
    tenant: Tenant,
    data: dict[str, Any],
    actor: AbstractBaseUser | AnonymousUser | None = None,
    korting: KassaKorting | None = None,
) -> PlaceOrderResult:
    """Plaats een order voor LATER (modus "Nieuwe bestelling", COMMIT_4c).

    Hergebruikt ``create_order`` voor pickup/delivery. Betaling nu (contant/pin)
    of later ("cod" = betaalt bij afhalen). De order blijft in de normale
    pickup/delivery-status (niet "completed" - afhalen is COMMIT_6). Idempotent
    op ``idempotency_key``. Tenant-scoped resolutie van klant/locatie/producten;
    ``create_order`` is fail-closed op datum-bij-fulfilment.
    """
    from datetime import datetime as _datetime

    from customers.models import Customer
    from customers.services import create_customer
    from orders.models import PickupLocation

    key = data["idempotency_key"]
    existing = Order.objects.for_tenant(tenant).filter(idempotency_key=key).first()
    if existing is not None:
        return PlaceOrderResult(order=existing, created=False)

    ctype = data["customer_type"]
    if ctype == "existing":
        customer = Customer.objects.for_tenant(tenant).filter(pk=data["existing_customer"]).first()
        if customer is None:
            raise ValueError(gettext("Klant niet gevonden."))
    elif ctype == "new":
        customer = create_customer(
            tenant=tenant,
            name=data["new_customer_name"],
            email=data["new_customer_email"],
            phone=data.get("new_customer_phone", ""),
            actor=actor,
        )
    else:
        customer = get_or_create_counter_customer(tenant)

    # Zelfde buitendeur (_CheckoutLineSerializer) als afrekenen, dus ook hier kan
    # een vrije regel binnenkomen: dezelfde gedeelde mapper, hetzelfde plafond.
    cap = effective_free_amount_cap(KassaSettings.objects.filter(tenant=tenant).first())
    line_inputs = [line_input_from_payload(line, amount_cap=cap) for line in data["lines"]]

    ftype = data["fulfilment_type"]
    payment = data["payment"]
    order_payment_method = "cod" if payment == "later" else payment

    pickup_date = None
    pickup_location = None
    pickup_time = None
    delivery_date = None
    shipping_address = None

    if ftype == "pickup":
        pickup_date = data["pickup_date"]
        pickup_location = (
            PickupLocation.objects.for_tenant(tenant).filter(pk=data["pickup_location"]).first()
        )
        if pickup_location is None:
            raise ValueError(gettext("Afhaallocatie niet gevonden."))
        raw_time = (data.get("pickup_time_start") or "").strip()
        if raw_time:
            try:
                pickup_time = _datetime.strptime(raw_time, "%H:%M").time()
            except ValueError as exc:
                raise ValueError(gettext("Ongeldig tijdslot.")) from exc
        # Fail-closed vangnet (ADR-0002 regel 2): bij tijdsblokken-aan moet de
        # tijd een beschikbaar slot zijn. list_slots_for geeft [] als de feature
        # op tenant-/locatie-niveau uitstaat -> geen eis.
        from orders.services.slot_availability import list_slots_for

        slots = list_slots_for(tenant, pickup_location, pickup_date)
        if slots:
            available = {s["start"].strftime("%H:%M") for s in slots if not s["is_full"]}
            if raw_time not in available:
                raise ValueError(gettext("Kies een geldig tijdslot."))
    else:  # delivery
        delivery_date = data["delivery_date"]
        shipping_address = {
            "shipping_name": customer.name,
            "shipping_address_1": data["address_1"],
            "shipping_postcode": data["postcode"],
            "shipping_city": data["city"],
        }

    voorbereid = prepare_kassa_korting(
        tenant,
        met_klantmail(korting, customer),
        payment_method=order_payment_method,
    )

    with transaction.atomic():
        order, _token = create_order(
            customer=customer,
            # Per-klant korting: een gekozen/bestaande klant met webshop-account
            # krijgt zijn korting ook aan de kassa (afhaal/bezorg). new/counter
            # leveren geen account op -> account_for_customer geeft veilig None.
            account=account_for_customer(customer),
            lines=line_inputs,
            fulfilment_type=ftype,
            payment_method=order_payment_method,
            tenant=tenant,
            price_category_slug=customer.effective_price_category_slug,
            pickup_date=pickup_date,
            pickup_location=pickup_location,
            pickup_time_start=pickup_time,
            delivery_date=delivery_date,
            shipping_address=shipping_address,
            notes=data.get("notes", ""),
            created_via=OrderCreatedVia.KASSA,
            idempotency_key=str(key),
            promo=voorbereid.promo,
        )
        if tenant.gift_vouchers_enabled:
            refuse_voucher_for_later(order)  # geen betaald-scherm of print: bon bij Verkoop
        apply_kassa_korting(order, voorbereid, user=actor)
        # Betaling nu: contant/pin vastleggen en de order doorzetten naar
        # processing (betaald, maar voor later - dus NIET completed). Bij "later"
        # (cod) zet create_order de order al op processing.
        if payment in ("contant", "pin"):
            record_counter_payment(order=order, method=payment, amount=order.total)
            if order.status == "pending":
                OrderStatusService().transition(
                    order,
                    "processing",
                    via="system",
                    skip_auto_invoice=True,
                    reason="Kassa-bestelling betaald",
                )

    return PlaceOrderResult(order=order, created=True)
