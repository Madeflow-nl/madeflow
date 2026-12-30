"""Webshop-checkout service-laag: de flow achter het publieke order-endpoint.

Deze module brengt de webshop-checkout naar het bewezen kassa-sjabloon
(``kassa/services/checkout.py``): de view (``api.views.webshop_order``) doet
HTTP/binding/response, deze service doet de flow. ``place_webshop_order`` is de
orkestratie (resolutie/validatie, klant, afhaaldatum, adres, order-creatie,
writeback, betaling); ``replay_webshop_order`` dekt de idempotency-replay. Zie
``docs/features/webshop-checkout.md`` voor de lagen en de bewuste
ADR-0002-afwijking.

Mock-pad: patch ``PaymentService`` en ``is_pickup_date_available`` op deze module
(``orders.services.webshop_checkout.*``), niet meer op de view-namespace.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from mollie.api.error import Error as MollieError

from core.logging import get_logger
from customers.models import Customer
from customers.services.customer_lookup import find_or_create_customer_by_email
from orders.models import Order, OrderCreatedVia, OrderStatusLog, PickupLocation
from orders.services.available_dates import is_pickup_date_available
from orders.services.boeking import boeking_betaalfout, boeking_mengfout
from orders.services.checkout_content_version import controleer_getoonde_tekst
from orders.services.checkout_payment_validation import block_cod_bij_bezorgen
from orders.services.line_text_snapshot import ShownVersion
from orders.services.order_create import OrderLineInput, create_order
from orders.services.order_creation_flow import settle_zero_amount_order
from orders.services.webshop_checkout_guest import (
    guest_recurring_refusal,
    recurring_payment_refusal,
    recurring_total_refusal,
)
from payments.services import PaymentService
from payments.services_btcpay import BtcpayError, BtcpayService
from pricing.services import get_effective_cutoff
from products.models import PriceCategory, Product
from recurring_orders.models import INTENT_STATUS_PENDING, RecurringCheckoutIntent
from recurring_orders.services.checkout_first_payment import (
    checkout_needs_first_payment,
    start_checkout_first_payment,
)
from recurring_orders.services.checkout_intent import (
    CheckoutIntentValidationError,
    save_checkout_intent,
)
from recurring_orders.services.consent import (
    DIRECT_DEBIT_CONSENT_REQUIRED,
    build_consent_snapshot,
)
from recurring_orders.services.mandate import (
    PAYMENT_METHOD_DIRECT_DEBIT,
    direct_debit_refusal_reason,
)
from recurring_orders.services.self_start import (
    REASON_NIET_GRATIS,
    REASON_NIETS_TE_BETALEN,
    klant_betaalt_niets,
    nulpad_voor_bestelling,
)

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from core.models import Tenant
    from gifts.services.checkout import WebshopGift
    from gifts.services.quote import GiftCredential
    from gifts.services.redemption import GiftRedemption

logger = get_logger(__name__)


@dataclass(frozen=True)
class WebshopReplayResult:
    """Resultaat van een idempotency-replay-hit.

    ``order`` is de bestaande order die bij de idempotency_key hoort;
    ``checkout_url`` is de (opnieuw opgehaalde) Mollie-betaallink, of ``None``
    voor niet-Mollie-orders of als de lookup faalde (fail-open).
    """

    order: Order
    checkout_url: str | None


def replay_webshop_order(
    tenant: Tenant,
    idempotency_key: str | None,
    *,
    recurring_intent: dict[str, Any] | None = None,
    account: CustomerAccount | None = None,
    client_ip: str | None = None,
    gift: GiftCredential | None = None,
) -> WebshopReplayResult | None:
    """Geef de bestaande order terug bij een dubbele submit met dezelfde key.

    Waarheids-contract: ``None`` betekent "geen replay, ga door met een verse
    order-creatie". Een resultaat betekent "deze key is al gebruikt, geef de
    bestaande order (en eventueel de betaallink) terug met 200".

    Fail-closed op de key: een lege/``None`` key query't NIET op
    ``idempotency_key=None`` (dat zou een willekeurige key-loze order matchen) en
    geeft direct ``None``. Tenant-gescopet via ``for_tenant`` zodat een key van
    tenant A nooit een order van tenant B teruggeeft. Voor een Mollie-order wordt
    de checkout_url opnieuw opgehaald via
    :pyfunc:`payments.services.PaymentService.get_pending_checkout_url` (zelf
    fail-open); een ontbrekende (``ImproperlyConfigured``) of ongeldige
    (``MollieError`` uit de client-constructie) tenant-key is ook fail-open met
    hetzelfde ``idempotency_mollie_lookup_failed``-event.
    """
    # audit: geen gebruikersactie - klant-actie webshop-checkout
    if not idempotency_key:
        return None
    existing = Order.objects.for_tenant(tenant).filter(idempotency_key=idempotency_key).first()
    if existing is None:
        return None
    _refuse_gift_replay(existing, gift, recurring=recurring_intent is not None)
    saved_intent: RecurringCheckoutIntent | None = None
    if recurring_intent is not None:
        intent_account = _validate_recurring_checkout(
            tenant=tenant,
            fulfilment_type=existing.fulfilment_type,
            recurring_intent=recurring_intent,
            account=account,
            order_payment_method=existing.payment_method,
        )
        _toets_nulpad_na_rekenen(existing, recurring_intent, intent_account)
        saved_intent = _save_recurring_checkout_intent(
            existing, recurring_intent, intent_account, client_ip
        )
    from recurring_orders.services.checkout_activation import (
        accepted_without_provider_settle,
        handle_checkout_intent_outcome,
    )

    if accepted_without_provider_settle(existing) and (
        saved_intent is None or saved_intent.status == INTENT_STATUS_PENDING
    ):
        # Een eerdere schedule-activatie kan best-effort zijn mislukt nadat de
        # order al was geaccepteerd. De idempotency-replay is voor COD,
        # on_account, demo en nulorders het duurzame retry-pad; deze methoden
        # krijgen immers geen latere providercallback.
        handle_checkout_intent_outcome(existing.pk, "paid")

    checkout_url: str | None = None
    if existing.payment_method == "mollie":
        try:
            checkout_url = PaymentService(tenant=existing.tenant).get_pending_checkout_url(existing)
        except (ImproperlyConfigured, MollieError):
            # Tenant-key na order-creatie verdwenen (``ImproperlyConfigured``) of
            # kapot/ongeldig (``MollieError`` uit de client-constructie): fail-open
            # met hetzelfde event als de helper-lookup, geen checkout_url in het
            # resultaat. Spiegelt het verse-order-pad (``_start_mollie_payment``).
            logger.warning(
                "idempotency_mollie_lookup_failed",
                order_number=existing.order_number,
            )

    logger.info(
        "idempotency_duplicate_prevented",
        order_number=existing.order_number,
        idempotency_key=str(idempotency_key),
    )
    return WebshopReplayResult(order=existing, checkout_url=checkout_url)


def _refuse_gift_replay(order: Order, gift: GiftCredential | None, *, recurring: bool) -> None:
    """Cadeauorder: alleen dezelfde sleutel plus hetzelfde cadeau, nooit herhalen."""
    from gifts.services.checkout import (
        gift_replay_refusal,
        settle_replayed_gift_order,
    )
    from gifts.services.quote import GiftCredential

    refusal = gift_replay_refusal(order, gift or GiftCredential(), recurring=recurring)
    if refusal is not None:
        raise CheckoutValidationError(*refusal)
    settle_replayed_gift_order(order)


@dataclass(frozen=True)
class CheckoutResolution:
    """Uitkomst van de prijscategorie- en betaalwijze-resolutie.

    Wat de view na de validatie nog nodig heeft voor de order-creatie:
    ``price_category_slug`` (prijsresolutie in ``create_order``),
    ``pickup_location`` (afhaaldatum-check + order), ``payment_term_days``
    (on_account) en ``account`` (doorgegeven aan ``create_order``).
    """

    account: CustomerAccount | None
    price_category_slug: str
    pickup_location: PickupLocation | None
    payment_term_days: int | None


class CheckoutValidationError(Exception):
    """Afwijzing in de checkout-validatie; draagt de HTTP-status voor de view.

    De view vertaalt dit één-op-één naar ``Response({"error": message}, status)``
    zodat boodschap en statuscode byte-voor-byte gelijk blijven aan de oude
    inline-checks (400 pickup-location/betaalwijze/Mollie-key, 403 on_account).
    """

    def __init__(self, message: str, status: int) -> None:
        self.message = message
        self.status = status
        super().__init__(message)


def _validate_recurring_checkout(
    *,
    tenant: Tenant,
    fulfilment_type: str,
    recurring_intent: dict[str, Any],
    account: CustomerAccount | None,
    order_payment_method: str,
) -> CustomerAccount | None:
    """Mag deze herhaalwens mee? ``None`` terug betekent: gast, activatie via de mail."""
    if fulfilment_type != "pickup":
        raise CheckoutValidationError(_("Alleen een afhaalbestelling kan worden herhaald."), 400)
    if account is None:
        # Niet ingelogd: alleen de gastregels, nooit de klant-poort (die zou verraden
        # of het e-mailadres al een account heeft).
        refusal = guest_recurring_refusal(
            tenant=tenant,
            recurring_intent=recurring_intent,
            order_payment_method=order_payment_method,
        )
        if refusal is not None:
            raise CheckoutValidationError(refusal, 400)
        return None
    if (
        not account.is_active
        or account.tenant_id != tenant.id
        or account.customer.tenant_id != tenant.id
    ):
        raise CheckoutValidationError("Herhaalintentie hoort niet bij dit klantaccount.", 403)
    payment_method = recurring_intent.get("payment_method", "")
    if payment_method == PAYMENT_METHOD_DIRECT_DEBIT:
        # Fail-closed vangnet naast de serializer (ADR-0002 regel 2).
        if recurring_intent.get("direct_debit_consent") is not True:
            raise CheckoutValidationError(_(DIRECT_DEBIT_CONSENT_REQUIRED), 400)
        order_refusal = recurring_payment_refusal(order_payment_method, payment_method)
        if order_refusal is not None:
            raise CheckoutValidationError(order_refusal, 400)
        reason = direct_debit_refusal_reason(tenant, account.customer)
        if reason is not None:
            raise CheckoutValidationError(reason, 400)
    elif not account.allows_on_account and not (
        # 100% korting zonder incasso: voorlopig door; of de bestelling echt niets kost,
        # toetst `_toets_nulpad_na_rekenen` zodra de order er is.
        klant_betaalt_niets(account)
        and payment_method in ("", "on_account")
    ):
        raise CheckoutValidationError("Klantaccount mag geen herhaalbestelling starten.", 403)
    return account


def _toets_nulpad_na_rekenen(
    order: Order, recurring_intent: dict[str, Any], account: CustomerAccount | None
) -> None:
    """Klopt de keuze voor een klant met 100% korting nu het bedrag bekend is?

    Waarheids-contract (besluit van de productowner 14 nov 2026, 1a): binnen de checkout-transactie,
    na het rekenen. Kost de bestelling hem echt niets (``nulpad_voor_bestelling``),
    dan geen incasso en geen betaalwijze per keer (400 ``REASON_NIETS_TE_BETALEN``):
    een machtiging van nul is nooit te bevestigen. Kost hij wel iets en koopt hij niet
    op rekening, dan moet het incasso zijn (400 ``REASON_NIET_GRATIS``). De order rolt
    dan mee terug. Voor elke andere klant doet dit niets (geen query).
    """
    if account is None or not klant_betaalt_niets(account):
        return
    gekozen = recurring_intent.get("payment_method", "")
    nulpad = nulpad_voor_bestelling(account, order)
    if nulpad and gekozen not in ("", "on_account"):
        raise CheckoutValidationError(_(REASON_NIETS_TE_BETALEN), 400)
    if not nulpad and not account.allows_on_account and gekozen != PAYMENT_METHOD_DIRECT_DEBIT:
        raise CheckoutValidationError(_(REASON_NIET_GRATIS), 400)


def _save_recurring_checkout_intent(
    order: Order,
    recurring_intent: dict[str, Any],
    account: CustomerAccount | None,
    client_ip: str | None = None,
) -> RecurringCheckoutIntent:
    """Bewaar de herhaalwens; zonder account (gast) wacht hij na betalen op activatie."""
    if account is not None and order.customer_id != account.customer_id:
        raise CheckoutValidationError("Herhaalintentie hoort niet bij dit klantaccount.", 403)
    consent_snapshot: dict[str, object] = {}
    if recurring_intent.get("payment_method", "") == PAYMENT_METHOD_DIRECT_DEBIT:
        consent_snapshot = build_consent_snapshot(
            order=order, recurring_intent=recurring_intent, given_at=timezone.now()
        )
    try:
        return save_checkout_intent(
            tenant=order.tenant,
            source_order=order,
            frequency=recurring_intent["frequency"],
            weekday_mask=recurring_intent.get("weekday_mask", []),
            interval_days=recurring_intent.get("interval_days"),
            start_date=recurring_intent["start_date"],
            payment_method=recurring_intent.get("payment_method", ""),
            actor_user=account.user if account is not None else None,
            consent_snapshot=consent_snapshot,
            consent_ip=client_ip or None,
            requires_activation=account is None,
        )
    except (CheckoutIntentValidationError, KeyError) as exc:
        raise CheckoutValidationError(str(exc), 400) from exc


def resolve_and_validate_checkout(
    *,
    tenant: Tenant,
    account: CustomerAccount | None,
    payment_method: str,
    pickup_location_id: int | None,
) -> CheckoutResolution:
    """Los prijscategorie + afhaallocatie op en valideer de betaalwijze.

    Waarheids-contract (fail-closed): elke afwijzing gooit
    :class:`CheckoutValidationError` met exact de boodschap + status van de oude
    view-check. De prijscategorie wordt één keer opgelost (slug én object uit
    dezelfde bron); zonder default-categorie valt de slug terug op ``"retail"`` en
    de effective methods op ``["mollie"]`` (bewaakt door de COMMIT_1-fallbacktest).
    Elke query is tenant-gescopet.
    """
    # audit: geen gebruikersactie - klant-actie webshop-checkout
    price_category, price_category_slug, pickup_location = resolve_checkout_price_context(
        tenant=tenant, account=account, pickup_location_id=pickup_location_id
    )

    from orders.services.checkout_payment_validation import validate_checkout_payment

    payment_term_days = validate_checkout_payment(
        tenant=tenant,
        account=account,
        payment_method=payment_method,
        price_category=price_category,
        pickup_location=pickup_location,
    )

    return CheckoutResolution(
        account=account,
        price_category_slug=price_category_slug,
        pickup_location=pickup_location,
        payment_term_days=payment_term_days,
    )


def resolve_checkout_price_context(
    *, tenant: Tenant, account: CustomerAccount | None, pickup_location_id: int | None
) -> tuple[PriceCategory | None, str, PickupLocation | None]:
    """Prijscategorie (object + slug uit dezelfde bron) en afhaallocatie, zonder betaalcheck.

    Gedeeld door de gewone checkout en de cadeauquote, zodat beide met exact dezelfde
    prijscontext rekenen. Zonder default-categorie valt de slug terug op ``"retail"``.
    """
    # audit: geen gebruikersactie - readonly resolutie voor checkout en quote
    price_category: PriceCategory | None
    # Alleen een actief account van deze bakkerij telt; een account van een andere
    # bakkerij (sessiecookie op een vreemde host) rekent als gast.
    if account and account.is_active and account.tenant_id == tenant.pk:
        price_category = account.customer.price_category
        price_category_slug = price_category.slug
    else:
        price_category = PriceCategory.objects.filter(tenant=tenant, is_default=True).first()
        price_category_slug = price_category.slug if price_category else "retail"

    # Afhaallocatie (indien meegestuurd), tenant-gescopet.
    pickup_location: PickupLocation | None = None
    if pickup_location_id:
        pickup_location = (
            PickupLocation.objects.for_tenant(tenant)
            .filter(pk=pickup_location_id, is_active=True)
            .first()
        )
        if pickup_location is None:
            raise CheckoutValidationError("Pickup location not found.", 400)
    return price_category, price_category_slug, pickup_location


def build_webshop_address_data(data: dict[str, Any]) -> dict[str, str]:
    """Bouw de billing/shipping-adresdict uit de gevalideerde checkout-data.

    Pure functie (geen DB). Billing valt terug op de klantnaam als er geen
    billing_name is meegestuurd; bij een delivery zonder apart billing-adres wordt
    het shipping-adres naar billing gekopieerd.
    """
    address_data: dict[str, str] = {
        "billing_name": data.get("billing_name") or data["customer_name"],
        "billing_email": data["customer_email"],
        "billing_phone": data.get("customer_phone", ""),
        "billing_company": data.get("billing_company", ""),
        "billing_address_1": data.get("billing_address_1", ""),
        "billing_postcode": data.get("billing_postcode", ""),
        "billing_city": data.get("billing_city", ""),
        "billing_country": data.get("billing_country", ""),
        "billing_vat_id": data.get("billing_vat_id", ""),
        "billing_kvk_number": data.get("billing_kvk_number", ""),
    }

    if data["fulfilment_type"] == "delivery":
        address_data["shipping_company"] = data.get("shipping_company", "")
        address_data["shipping_name"] = data.get("shipping_name", "")
        address_data["shipping_address_1"] = data.get("shipping_address_1", "")
        address_data["shipping_postcode"] = data.get("shipping_postcode", "")
        address_data["shipping_city"] = data.get("shipping_city", "")
        address_data["shipping_country"] = data.get("shipping_country", "NL")
        # Adresdelen uit de serializer (splits_adres_nl); ontbreken = niet zeker.
        for deel in ("shipping_street", "shipping_house_number", "shipping_house_number_suffix"):
            if deel in data:
                address_data[deel] = data[deel]

        # Geen apart billing-adres: kopieer shipping -> billing.
        if not data.get("billing_address_1"):
            address_data["billing_name"] = data.get("shipping_name") or data["customer_name"]
            address_data["billing_company"] = data.get("shipping_company", "")
            address_data["billing_address_1"] = data.get("shipping_address_1", "")
            address_data["billing_postcode"] = data.get("shipping_postcode", "")
            address_data["billing_city"] = data.get("shipping_city", "")
            address_data["billing_country"] = data.get("shipping_country", "NL")

    return address_data


def _writeback_address(
    *, customer: Customer, kind: str, addr: dict[str, str], allow_overwrite: bool
) -> None:
    """Schrijf een adres terug, met een grendel voor de gast-checkout.

    Waarheids-contract: met ``allow_overwrite=False`` (gast-checkout op een
    bestaand klantrecord) wordt een al bestaand adres nooit aangepast of
    verwijderd; er wordt hoogstens een ontbrekend adres aangevuld. Zonder die
    grendel kon iedereen die het e-mailadres van een klant kende diens adres
    overschrijven of wissen (`docs/audit/REDTEAM_2026-08-19.md` R1, bijvangst).
    """
    from customers.models import Address
    from customers.services import upsert_customer_address

    if not allow_overwrite and Address.objects.filter(customer=customer, kind=kind).exists():
        return
    upsert_customer_address(customer, kind, addr)


def writeback_customer_from_checkout(
    *,
    customer: Customer,
    data: dict[str, Any],
    address_data: dict[str, str],
    order_number: str | None,
    allow_address_overwrite: bool = False,
) -> None:
    """Schrijf adres- en bedrijfsvelden best-effort terug naar de Customer.

    Waarheids-contract: bewust búíten de order-transactie en fail-safe. Elke
    fout wordt gelogd maar laat de bestelling slagen (de order bestaat al). Twee
    losse ``try/except`` zodat een adres-fout de bedrijfsveld-writeback niet
    overslaat; bedrijfsvelden worden alleen ingevuld als ze nog leeg zijn.

    ``allow_address_overwrite`` staat alleen aan als de besteller aantoonbaar de
    eigenaar van het klantrecord is (ingelogd account). Default fail-closed: een
    gast-checkout vult hoogstens een ontbrekend adres aan.
    """
    # audit: geen gebruikersactie - klant-actie webshop-checkout
    try:
        billing_addr = {
            "company": address_data.get("billing_company", ""),
            "address_1": address_data.get("billing_address_1", ""),
            "postcode": address_data.get("billing_postcode", ""),
            "city": address_data.get("billing_city", ""),
        }
        _writeback_address(
            customer=customer,
            kind="billing",
            addr=billing_addr,
            allow_overwrite=allow_address_overwrite,
        )

        if data["fulfilment_type"] == "delivery":
            shipping_addr = {
                "company": address_data.get("shipping_company", ""),
                "address_1": address_data.get("shipping_address_1", ""),
                "postcode": address_data.get("shipping_postcode", ""),
                "city": address_data.get("shipping_city", ""),
            }
            _writeback_address(
                customer=customer,
                kind="shipping",
                addr=shipping_addr,
                allow_overwrite=allow_address_overwrite,
            )
    except Exception:
        logger.exception("address_writeback_failed", order_number=order_number)

    try:
        updated_fields: list[str] = []
        if not customer.company_name and data.get("billing_company"):
            customer.company_name = data["billing_company"]
            updated_fields.append("company_name")
        if not customer.vat_id and data.get("billing_vat_id"):
            customer.vat_id = data["billing_vat_id"]
            updated_fields.append("vat_id")
        if not customer.kvk_number and data.get("billing_kvk_number"):
            customer.kvk_number = data["billing_kvk_number"]
            updated_fields.append("kvk_number")
        if updated_fields:
            updated_fields.append("updated_at")
            customer.save(update_fields=updated_fields)
    except Exception:
        logger.exception("company_writeback_failed", order_number=order_number)


@dataclass(frozen=True)
class PlaceWebshopOrderResult:
    """Resultaat van een geslaagde webshop-order-plaatsing (201-pad in de view).

    ``plain_token`` is het klare tracking-token voor de response; ``checkout_url``
    en ``payment_error`` zijn Mollie-afhankelijk (beide None voor cod/on_account);
    ``demo_mode`` markeert een demo-tenant (Mollie overgeslagen).
    """

    order: Order
    # repr=False: Sentry neemt frame-vars als repr mee; het volgtoken verloopt nooit.
    plain_token: str = field(repr=False)
    checkout_url: str | None
    payment_error: str | None
    demo_mode: bool


def _check_pickup_date(
    data: dict[str, Any], pickup_location: PickupLocation | None, tenant: Tenant
) -> None:
    """Weiger een afhaaldatum die niet meer beschikbaar is (defense in depth)."""
    if data["fulfilment_type"] == "pickup" and data.get("pickup_date"):
        cutoff = get_effective_cutoff(tenant)
        if not is_pickup_date_available(
            data["pickup_date"],
            pickup_location,
            tenant,
            cutoff.cutoff_time,
            cutoff.order_cutoff_days,
        ):
            raise CheckoutValidationError(
                _("Deze afhaaldatum is niet meer beschikbaar. Kies een andere datum."), 400
            )


def _block_kassa_only(tenant: Tenant, line_inputs: list[OrderLineInput]) -> None:
    """Fail-closed vangnet (ADR-0002 R2): alleen-kassa-producten mogen niet via de webshop.

    ``create_order`` blijft ongemoeid (gedeeld met de kassa, die ze juist wel mag verkopen).
    """
    kassa_only_ids = list(
        Product.objects.for_tenant(tenant)
        .filter(pk__in=[li.product_id for li in line_inputs])
        .kassa_only()
        .values_list("pk", flat=True)
    )
    if kassa_only_ids:
        logger.warning("webshop_kassa_only_blocked", product_ids=kassa_only_ids)
        raise CheckoutValidationError(
            _("Een of meer producten zijn alleen aan de kassa verkrijgbaar."), 400
        )


def _block_boeking_gemengd(tenant: Tenant, lines: list[dict[str, Any]]) -> None:
    """Fail-closed vangnet (ADR-0002 R2): een boeking gaat nooit samen met iets anders.

    Staat vooraan in ``place_webshop_order``, dus vóór er een klant of order ontstaat.
    """
    melding = boeking_mengfout(tenant, [line["product_id"] for line in lines])
    if melding is not None:
        logger.warning("webshop_boeking_gemengd_blocked", lines=len(lines))
        raise CheckoutValidationError(melding, 400)


def _block_boeking_niet_vooraf(tenant: Tenant, data: dict[str, Any]) -> None:
    """Fail-closed vangnet (ADR-0002 R2): een boeking alleen met Mollie of Bitcoin.

    Staat vooraan in ``place_webshop_order``, dus vóór er een klant of order ontstaat.
    """
    product_ids = [line["product_id"] for line in data["lines"]]
    melding = boeking_betaalfout(tenant, product_ids, data["payment_method"])
    if melding is not None:
        logger.warning("webshop_boeking_niet_vooraf_blocked", method=data["payment_method"])
        raise CheckoutValidationError(melding, 400)


def _apply_demo_shortcut(order: Order) -> None:
    """Demo-tenant: sla Mollie over en zet de order direct op processing (met status-log)."""
    # tenant-unscoped: net aangemaakte order (eigen pk)
    Order.objects.filter(pk=order.pk).update(
        status="processing",
        confirmation_email_sent_at=timezone.now(),
        bakery_notification_sent_at=timezone.now(),
    )
    OrderStatusLog.objects.create(
        order=order,
        old_status="pending",
        new_status="processing",
        via="demo",
        reason="Demo checkout - Mollie skipped",
    )


def _start_mollie_payment(
    order: Order,
    plain_token: str,
    build_absolute_uri: Callable[[str], str],
    intent: RecurringCheckoutIntent | None = None,
) -> tuple[str | None, str | None]:
    """Start de Mollie-betaling; geef ``(checkout_url, payment_error)`` terug.

    Fail-safe: de order bestaat al, dus een Mollie-/config-fout wordt gelogd en
    levert een ``payment_error`` i.p.v. een 500. ``ImproperlyConfigured`` is het
    vangnet voor het geval de buitendeur-key-guard omzeild is. De redirect-URL
    respecteert het huidige domein (shop vs backoffice) via ``build_absolute_uri``.
    """
    try:
        try:
            return_path = reverse("shop-payment-return", kwargs={"tracking_token": plain_token})
        except NoReverseMatch:
            return_path = reverse("payments:return", kwargs={"order_id": order.pk})

        redirect_url = build_absolute_uri(return_path)
        webhook_url = build_absolute_uri("/api/payments/webhook/")

        service = PaymentService(tenant=order.tenant)
        if intent is not None and checkout_needs_first_payment(intent):
            # Vaste bestelling met incasso zonder lopende machtiging: deze betaling
            # legt de machtiging vast (docs/features/vaste-bestelling-als-gast.md).
            started = start_checkout_first_payment(
                service=service,
                order=order,
                intent=intent,
                redirect_url=redirect_url,
                webhook_url=webhook_url,
            )
            if started is not None:
                return started[1], None
        _payment, checkout_url = service.create_payment(
            order=order,
            redirect_url=redirect_url,
            webhook_url=webhook_url,
        )
        return checkout_url, None
    except (MollieError, ImproperlyConfigured) as exc:
        logger.error(
            "mollie_payment_create_failed",
            order_number=order.order_number,
            error=str(exc),
        )
        return None, _("Betaling kon niet worden gestart. Probeer het later opnieuw.")


def _start_btcpay_payment(
    order: Order, plain_token: str, build_absolute_uri: Callable[[str], str]
) -> tuple[str | None, str | None]:
    """Start de BTCPay-betaling; zelfde vorm/contract als ``_start_mollie_payment``.

    Fail-safe: de order bestaat al, dus een node-/config-fout wordt gelogd en
    levert een ``payment_error`` i.p.v. een 500; de order blijft pending zodat
    de klant later opnieuw kan betalen. De webhook staat op de BTCPay-store
    zelf geconfigureerd (COMMIT_4), dus hier gaat alleen de redirect-URL mee.
    """
    try:
        try:
            return_path = reverse("shop-payment-return", kwargs={"tracking_token": plain_token})
        except NoReverseMatch:
            return_path = reverse("payments:return", kwargs={"order_id": order.pk})

        redirect_url = build_absolute_uri(return_path)
        _payment, checkout_url = BtcpayService(order.tenant).create_invoice(
            order, redirect_url=redirect_url
        )
        return checkout_url, None
    except (BtcpayError, ImproperlyConfigured, ValueError) as exc:
        logger.error(
            "btcpay_payment_create_failed",
            order_number=order.order_number,
            error=str(exc),
        )
        return None, _("Betaling kon niet worden gestart. Probeer het later opnieuw.")


def _prepare_gift(
    tenant: Tenant, account: CustomerAccount | None, data: dict[str, Any]
) -> tuple[WebshopGift | None, dict[str, Any]]:
    """Cadeau vóór iedere betaalcontrole; bij EUR 0 geen betaalkeuze of providerconfig."""
    from gifts.services.checkout import prepare_webshop_gift

    gift = prepare_webshop_gift(tenant=tenant, account=account, data=data)
    if gift is None:
        return None, data
    return gift, {**data, "payment_method": gift.payment_method}


def _checkout_resolution(
    tenant: Tenant, account: CustomerAccount | None, data: dict[str, Any], gift: WebshopGift | None
) -> CheckoutResolution:
    if gift is not None:
        return gift.resolution
    from promotions.services.checkout import is_free_promo_only

    if data["fulfilment_type"] == "digital" or is_free_promo_only(data):
        # Recepten per mail of alleen het actiecode-cadeau: gratis, dus geen betaalwijze
        # te toetsen; wel de prijscategorie (en bij afhalen de locatie).
        _cat, slug, location = resolve_checkout_price_context(
            tenant=tenant, account=account, pickup_location_id=data.get("pickup_location_id")
        )
        return CheckoutResolution(
            account=account,
            price_category_slug=slug,
            pickup_location=location,
            payment_term_days=None,
        )
    return resolve_and_validate_checkout(
        tenant=tenant,
        account=account,
        payment_method=data["payment_method"],
        pickup_location_id=data.get("pickup_location_id"),
    )


def _checkout_atomic(
    recurring_intent: dict[str, Any] | None, gift: WebshopGift | None, free_promo: bool = False
) -> AbstractContextManager[Any]:
    """Eén outer transactie zodra herhaalwens of cadeau samen met de order moet slagen."""
    if recurring_intent is not None or gift is not None or free_promo:
        return transaction.atomic()
    return nullcontext()


def _gift_redemption(gift: WebshopGift | None) -> GiftRedemption | None:
    return gift.redemption if gift is not None else None


def _settle_gift(gift: WebshopGift | None, order: Order) -> None:
    if gift is not None:
        gift.settle(order)


def _block_winkel_dicht(tenant: Tenant, voorbeeld: bool) -> None:
    """Vangnet achter de gate (docs/features/winkel-dicht.md).

    Ook via een andere host (``backoffice.{domein}/api/``) geen bestelling in een
    dichte winkel; alleen met een geldige voorbeeldcookie.
    """
    if tenant.winkel_dicht and not voorbeeld:
        raise CheckoutValidationError(_("Deze winkel is nog niet open."), 403)


def _block_digitaal(tenant: Tenant, data: dict[str, Any]) -> None:
    """Vangnet voor recepten per mail (docs/features/digitale-download.md)."""
    from orders.services.digitaal import digitaal_checkoutfout

    melding = digitaal_checkoutfout(tenant, data)
    if melding is not None:
        raise CheckoutValidationError(melding, 400)


def _block_rekeningklant(
    tenant: Tenant, data: dict[str, Any], account: CustomerAccount | None
) -> None:
    """Toets de rekeningklant voordat gratis/gift-normalisatie de betaalkeuze wijzigt."""
    from orders.services.checkout_customer import rekeningklant_fout

    if data["payment_method"] != "on_account":
        return
    melding = rekeningklant_fout(
        tenant=tenant, account=account, customer_email=data["customer_email"]
    )
    if melding is not None:
        raise CheckoutValidationError(melding, 400)


def _checkout_customer(
    tenant: Tenant,
    data: dict[str, Any],
    account: CustomerAccount | None,
    intent_account: CustomerAccount | None,
) -> tuple[Customer, bool]:
    """De klant (gebonden of via de lookup), plus of de checkout mag terugschrijven (M-04)."""
    klant_account = intent_account or (account if data["payment_method"] == "on_account" else None)
    if klant_account is not None:
        customer, nieuw = klant_account.customer, False
    else:
        customer, nieuw = find_or_create_customer_by_email(
            tenant=tenant,
            name=data["customer_name"],
            email=data["customer_email"],
            phone=data.get("customer_phone", ""),
        )
    return customer, nieuw or (account is not None and account.customer_id == customer.pk)


def _shown(items: list[dict[str, Any]] | None) -> dict[int, ShownVersion] | None:
    """`shown_options` uit de serializer als ShownVersion per optie; None = oud protocol."""
    if items is None:
        return None
    return {item["option_id"]: ShownVersion(item["language"], item["version"]) for item in items}


def _eigen_account(tenant: Tenant, account: CustomerAccount | None) -> CustomerAccount | None:
    """Vangnet onder ``get_customer_account``: alleen een account van deze bakkerij telt.

    Een account van een andere bakkerij (sessiecookie op een vreemde host) bestelt hier
    als gast, zonder korting, prijscategorie of opgeslagen adres.
    """
    if account is not None and account.tenant_id != tenant.pk:
        return None
    return account


def place_webshop_order(
    *,
    tenant: Tenant,
    data: dict[str, Any],
    account: CustomerAccount | None,
    idempotency_key: str | None,
    session_key: str | None,
    build_absolute_uri: Callable[[str], str],
    dough_holder: str | None = None,
    client_ip: str | None = None,
    voorbeeld: bool = False,
    language: str = "",
) -> PlaceWebshopOrderResult:
    """Orkestreer de webshop-checkout na de replay/Turnstile-rand van de view.

    Dunne aaneenschakeling: resolutie/validatie -> klant -> afhaaldatum -> adres ->
    orderregels -> kassa-only-vangnet -> ``create_order`` -> writeback -> betaling.
    Domein-excepties passeren naar de view voor de HTTP-vertaling:
    :class:`CheckoutValidationError` (400/403; resolutie, afhaaldatum, kassa-only) en
    ``SlotFullError`` / ``ValueError`` / ``ValidationError`` uit ``create_order``.

    Mock-pad: patch ``PaymentService`` en ``is_pickup_date_available`` op
    ``orders.services.webshop_checkout`` (niet meer op de view-namespace).
    """
    _block_winkel_dicht(tenant, voorbeeld)
    _block_rekeningklant(tenant, data, account)
    block_cod_bij_bezorgen(data)
    # De herhaalintentie hieronder krijgt het aangeboden account en weigert zelf.
    aangeboden_account = account
    account = _eigen_account(tenant, account)
    _block_digitaal(tenant, data)
    _block_boeking_gemengd(tenant, data["lines"])
    _block_boeking_niet_vooraf(tenant, data)
    gift, data = _prepare_gift(tenant, account, data)
    from promotions.services.checkout import (
        free_promo_only_data,
        prepare_webshop_promo,
        settle_free_promo_only,
    )

    promo = prepare_webshop_promo(tenant, data, has_gift=gift is not None)
    free_promo, data = free_promo_only_data(data)
    recurring_intent = data.get("recurring_intent")
    intent_account: CustomerAccount | None = None
    if recurring_intent is not None:
        if not isinstance(recurring_intent, dict):
            raise CheckoutValidationError("Ongeldige herhaalintentie.", 400)
        intent_account = _validate_recurring_checkout(
            tenant=tenant,
            fulfilment_type=data["fulfilment_type"],
            recurring_intent=recurring_intent,
            account=aangeboden_account,
            order_payment_method=data["payment_method"],
        )

    resolution = _checkout_resolution(tenant, account, data, gift)
    customer, schrijf_terug = _checkout_customer(tenant, data, account, intent_account)
    _check_pickup_date(data, resolution.pickup_location, tenant)
    address_data = build_webshop_address_data(data)

    line_inputs = [
        OrderLineInput(
            product_id=line["product_id"],
            quantity=line["quantity"],
            selected_option_ids=line.get("selected_option_ids", []),
            custom_text=line.get("custom_text"),
            shown_options=_shown(line.get("shown_options")),
        )
        for line in data["lines"]
    ]
    _block_kassa_only(tenant, line_inputs)
    # Getoonde tekst controleren vóór order, betaling of mail (COMMIT_49C001).
    controleer_getoonde_tekst(tenant=tenant, language=language, lines=line_inputs)

    saved_intent: RecurringCheckoutIntent | None = None
    with _checkout_atomic(recurring_intent, gift, free_promo):
        order, plain_token = create_order(
            customer=customer,
            lines=line_inputs,
            fulfilment_type=data["fulfilment_type"],
            payment_method=data["payment_method"],
            price_category_slug=resolution.price_category_slug,
            pickup_date=data.get("pickup_date"),
            delivery_date=data.get("delivery_date"),
            pickup_location=resolution.pickup_location,
            pickup_time_start=data.get("pickup_time_start"),
            shipping_address=address_data,
            notes=data.get("notes", ""),
            payment_term_days=resolution.payment_term_days,
            tenant=tenant,
            idempotency_key=idempotency_key,
            account=account,
            wants_invoice=data.get("wants_invoice", False),
            created_via=OrderCreatedVia.WEBSHOP,
            session_key=session_key,
            dough_holder=dough_holder,
            gift=_gift_redemption(gift),
            promo=promo,
            # Servergeresolvede taal van de bezoeker; nooit uit de body (COMMIT_49).
            language=language,
        )
        _settle_gift(gift, order)
        settle_free_promo_only(order, free_promo)
        if recurring_intent is not None:
            if intent_account is None:
                # Vangnet binnen de transactie: bij EUR 0 geen eerste incassobetaling
                # mogelijk, dus de order rolt terug in plaats van zonder machtiging te blijven.
                total_refusal = recurring_total_refusal(order.total)
                if total_refusal is not None:
                    raise CheckoutValidationError(total_refusal, 400)
            _toets_nulpad_na_rekenen(order, recurring_intent, intent_account)
            saved_intent = _save_recurring_checkout_intent(
                order, recurring_intent, intent_account, client_ip
            )

    if schrijf_terug:  # eigenaar (R1) of nieuw record; een gast op een bestaand record niet
        writeback_customer_from_checkout(
            customer=customer,
            data=data,
            address_data=address_data,
            order_number=order.order_number,
            allow_address_overwrite=account is not None and account.customer_id == customer.pk,
        )

    checkout_url: str | None = None
    payment_error: str | None = None
    if order.is_digital:
        from orders.services.digitaal import rond_digitaal_af

        rond_digitaal_af(order)
    elif data["payment_method"] == "mollie":
        if order.tenant.is_demo:
            _apply_demo_shortcut(order)
        elif order.total is not None and order.total <= 0:
            # EUR 0-order (bijv. 100%-kortingsklant): geen Mollie nodig. Direct
            # settelen zodat de order naar processing gaat en de bevestigingsmail
            # via de transitie-side-effects loopt. checkout_url blijft None; de
            # frontend leidt dan via tracking_token naar /bevestiging/.
            settle_zero_amount_order(order)
        else:
            checkout_url, payment_error = _start_mollie_payment(
                order, plain_token, build_absolute_uri, saved_intent
            )
    elif data["payment_method"] == "bitcoin":
        # Zelfde drie takken als het Mollie-pad: demo-shortcut vuurt vóór de
        # betaalstap, EUR 0 settelt zonder invoice, anders invoice op de node.
        if order.tenant.is_demo:
            _apply_demo_shortcut(order)
        elif order.total is not None and order.total <= 0:
            settle_zero_amount_order(order)
        else:
            checkout_url, payment_error = _start_btcpay_payment(
                order, plain_token, build_absolute_uri
            )

    from recurring_orders.services.checkout_activation import (
        accepted_without_provider_settle,
    )

    if recurring_intent is not None and accepted_without_provider_settle(order):
        from recurring_orders.services.checkout_activation import (
            handle_checkout_intent_outcome,
        )

        handle_checkout_intent_outcome(order.pk, "paid")

    return PlaceWebshopOrderResult(
        order=order,
        plain_token=plain_token,
        checkout_url=checkout_url,
        payment_error=payment_error,
        demo_mode=order.tenant.is_demo,
    )
