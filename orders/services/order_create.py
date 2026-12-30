# orders/services/order_create.py
"""
Order creation service — single entry point for all order creation.

Kassa, webshop, en B2B roepen dezelfde function aan.
Prijzen worden server-side opgehaald, nooit door de caller meegegeven.
"""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import date, time
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import transaction

from accounts.models import CustomerAccount
from customers.models import Customer
from orders.models import Order, PickupLocation
from orders.services.capacity_error import CapacityError, CapacityProblem
from orders.services.dough_pool_grouping import pool_groups, pool_shortages
from orders.services.order_create_persist import (
    _determine_production_date as _determine_production_date,
)
from orders.services.order_create_persist import create_order_header, populate_order_lines
from orders.services.order_create_prepare import (
    _get_product as _get_product,
)
from orders.services.order_create_prepare import (
    _validate_lines as _validate_lines,
)
from orders.services.order_create_prepare import (
    prepare_order_lines,
)
from orders.services.order_line_pricing import (
    _calculate_line_prices as _calculate_line_prices,
)
from orders.services.order_line_pricing import (
    _get_product_price as _get_product_price,
)
from orders.services.order_line_pricing import (
    _resolve_selected_options as _resolve_selected_options,
)
from orders.services.product_rules import ensure_products_available
from orders.services.slot_capacity import check_slot_capacity
from orders.services.slot_full_notify import notify_if_day_full
from orders.services.slot_hold import release_hold
from orders.services.verzenddag import adres_met_delen, post_plan
from products.models import Product
from products.services.dough_hold import release_cart_dough
from products.services.verzendproduct import verzendproduct_voor

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant
    from gifts.services.redemption import GiftRedemption
    from orders.services.verzenddag import PostPlan
    from promotions.services.redemption import PromoRedemptionInput


@dataclass
class OrderLineInput:
    """Input for a single order line: een product-regel OF een vrije regel (XOR).

    Een product-regel heeft `product_id`; een vrije regel (los bedrag) heeft
    `free_amount` + een tarief-bron (`preset_id` of `vat_category_id`) en laat
    `product_id` None. `_validate_lines` dwingt de XOR af.
    """

    product_id: int | None = None
    quantity: int = 1
    selected_option_ids: list[int] = field(default_factory=list)
    # Keuzes met aantal (ADR-0025); None = oud protocol via selected_option_ids.
    keuzes: list[tuple[int, int]] | None = None
    # Min/max/herhaling afdwingen; uit voor een offline nagestuurde verkoop (momentopname).
    keuzes_regels: bool = True
    custom_text: str | None = None
    # Vrije regel (product_id is dan None):
    free_amount: Decimal | None = None
    incl_vat: bool = True
    preset_id: int | None = None
    vat_category_id: int | None = None
    description: str = ""
    amount_cap: Decimal | None = None
    # Per optie de getoonde taal en versie (ShownVersion); None = oud protocol (COMMIT_49C001).
    shown_options: dict[int, Any] | None = None

    @property
    def is_free_line(self) -> bool:
        """True als dit een vrije regel is (los bedrag zonder product)."""
        return self.product_id is None


def _validate_delivery(
    pickup_date: date | None,
    delivery_date: date | None,
    shipping_address: dict[str, Any] | None,
) -> None:
    """Validate delivery order requirements."""
    if pickup_date is not None:
        raise ValueError("pickup_date must be None for delivery orders")
    if delivery_date is None:
        raise ValueError("delivery_date is required for delivery orders")
    if not shipping_address:
        raise ValueError("shipping_address is required for delivery orders")


def _validate_capacity(
    lines: list[OrderLineInput],
    products: dict[int, Product],
    fulfilment_date: date,
    tenant: Tenant,
    session_key: str | None = None,
    *,
    vak_als_plafond: bool = True,
    vergrendel: bool = True,
) -> None:
    """Check capacity for all products in the order, report all issues at once.

    ``fulfilment_date`` is de afhaal- óf bezorgdatum; beide stromen delen
    dezelfde productie-cap. De cap-lagen tellen per root (de familie samen), de
    voorraad per product: een variant met een eigen pot wordt daarna apart getoetst.

    ``vergrendel=False`` is de voorspelling (``orders/services/passende_dag.py``):
    exact deze toets, zonder transactie en grendels. Zo kunnen voorspelling en
    muur niet uit elkaar lopen.
    """
    from products.services.availability import check_and_reserve
    from products.services.stock_layer import aantallen_per_pot, voorraad_tekorten

    # Group requested qty per capacity_root
    qty_per_root: dict[int, tuple[Product, int]] = {}
    for line in lines:
        if line.product_id is None:
            continue  # vrije regel: geen product, geen capaciteits-verbruik
        prod = products[line.product_id]
        root = prod.capacity_root
        if root.pk in qty_per_root:
            existing_prod, existing_qty = qty_per_root[root.pk]
            qty_per_root[root.pk] = (existing_prod, existing_qty + line.quantity)
        else:
            qty_per_root[root.pk] = (root, line.quantity)

    problems: list[CapacityProblem] = []
    pool_groepen = pool_groups(list(qty_per_root.values()), tenant)
    # Een transactie om alle toetsen heen, maar alleen als er echt een gedeelde
    # pot meedoet: de grendels die eronder vallen (de pot, de productrij) blijven
    # dan staan tot de hele bestelling getoetst is, zodat een gelijktijdige
    # bestelling niet dezelfde vrije ruimte nog eens telt. Zonder pot blijft het
    # pad exact zoals het was, savepoints incluis.
    with transaction.atomic() if pool_groepen and vergrendel else nullcontext():
        # Eerst de potten als geheel: producten die elk apart passen kunnen
        # samen niet in de bak. De per-product-check ziet dat nooit.
        problems.extend(
            pool_shortages(
                pool_groepen, fulfilment_date, tenant, session_key, vergrendel=vergrendel
            )
        )

        # Vaste volgorde over de producten, net als over de potten: onder deze
        # transactie blijven de productgrendels staan tot het eind, en twee
        # bestellingen met dezelfde producten in omgekeerde mandje-volgorde
        # zouden anders op elkaar kunnen gaan wachten (deadlock).
        for _root_pk, (root_product, total_qty) in sorted(qty_per_root.items()):
            ok, available = check_and_reserve(
                root_product,
                fulfilment_date,
                tenant,
                total_qty,
                session_key,
                vak_als_plafond=vak_als_plafond,
                vergrendel=vergrendel,
            )
            if not ok:
                problems.append(
                    CapacityProblem(
                        product_id=root_product.pk,
                        product_name=root_product.name,
                        requested=total_qty,
                        available=available or 0,
                        fulfilment_date=fulfilment_date,
                    )
                )
        per_pot = aantallen_per_pot(
            (products[line.product_id], line.quantity)
            for line in lines
            if line.product_id is not None
        )
        problems.extend(
            CapacityProblem(
                product_id=tekort.product.pk,
                product_name=tekort.naam,
                requested=tekort.gevraagd,
                available=tekort.beschikbaar,
                fulfilment_date=fulfilment_date,
            )
            for tekort in voorraad_tekorten(per_pot, tenant)
        )
    if problems:
        raise CapacityError(problems)


def _get_shipping_product(tenant: Tenant, soort: str = "bezorgen") -> Product:
    """Get the shipping fee product for a verzendsoort (``verzendproduct_voor``)."""
    product = verzendproduct_voor(tenant, soort)
    if not product:
        raise ValueError("No active shipping fee product configured")
    if not product.vat_category:
        raise ValueError(
            "Het verzendkostenproduct heeft geen BTW-categorie. Stel deze in via de backoffice."
        )
    return product


def _effective_fulfilment_date(
    fulfilment_type: str,
    pickup_date: date | None,
    delivery_date: date | None,
) -> date | None:
    """Afhaal- of bezorgdatum; counter (toonbank) heeft geen fulfilment-datum.

    Beide stromen delen dezelfde datum-checks (beschikbaarheid, cutoff, cap).
    """
    if fulfilment_type == "pickup":
        return pickup_date
    if fulfilment_type == "delivery":
        return delivery_date
    return None


def _apply_shipping_address(order: Order, shipping_address: dict[str, Any]) -> None:
    """Apply shipping address fields to order."""
    # Billing fields
    order.billing_company = shipping_address.get("billing_company", "")
    order.billing_name = shipping_address.get("billing_name", "")
    order.billing_email = shipping_address.get("billing_email", "")
    order.billing_phone = shipping_address.get("billing_phone", "")
    order.billing_address_1 = shipping_address.get("billing_address_1", "")
    order.billing_address_2 = shipping_address.get("billing_address_2", "")
    order.billing_postcode = shipping_address.get("billing_postcode", "")
    order.billing_city = shipping_address.get("billing_city", "")
    order.billing_country = shipping_address.get("billing_country", "")
    order.billing_vat_id = shipping_address.get("billing_vat_id", "")
    order.billing_kvk_number = shipping_address.get("billing_kvk_number", "")

    # Shipping fields
    order.shipping_company = shipping_address.get("shipping_company", "")
    order.shipping_name = shipping_address.get("shipping_name", "")
    order.shipping_address_1 = shipping_address.get("shipping_address_1", "")
    order.shipping_address_2 = shipping_address.get("shipping_address_2", "")
    order.shipping_postcode = shipping_address.get("shipping_postcode", "")
    order.shipping_city = shipping_address.get("shipping_city", "")
    order.shipping_country = shipping_address.get("shipping_country", "")
    order.shipping_street = shipping_address.get("shipping_street")
    order.shipping_house_number = shipping_address.get("shipping_house_number")
    order.shipping_house_number_suffix = shipping_address.get("shipping_house_number_suffix")


def _apply_billing_defaults(order: Order, customer: Customer) -> None:
    """Vul billing-velden op de Order vanuit Customer als ze nog leeg zijn.

    Wordt aangeroepen bij ALLE order-types zodat pakbon, factuur en
    order detail altijd bedrijfsgegevens tonen.
    """
    if not order.billing_company:
        order.billing_company = customer.company_name
    if not order.billing_name:
        order.billing_name = customer.name
    if not order.billing_email:
        order.billing_email = customer.email
    if not order.billing_phone:
        order.billing_phone = customer.phone
    if not order.billing_vat_id:
        order.billing_vat_id = customer.vat_id
    if not order.billing_kvk_number:
        order.billing_kvk_number = customer.kvk_number

    # Adresregels vanuit Customer billing Address (als ze nog leeg zijn)
    billing_address = customer.addresses.filter(kind="billing").first()
    if billing_address:
        if not order.billing_address_1:
            order.billing_address_1 = billing_address.address_1
        if not order.billing_address_2:
            order.billing_address_2 = billing_address.address_2
        if not order.billing_postcode:
            order.billing_postcode = billing_address.postcode
        if not order.billing_city:
            order.billing_city = billing_address.city
        if not order.billing_country:
            order.billing_country = billing_address.country


def _release_soft_holds(
    *,
    tenant: Tenant,
    session_key: str | None,
    dough_holder: str | None,
    lines: list[OrderLineInput],
    fulfilment_date: date | None,
    slot: tuple[PickupLocation | None, date | None, time | None],
) -> None:
    """Geef vrij wat deze sessie vasthield nu de bestelling er echt staat.

    Twee soorten, allebei zacht en allebei met een eigen vervaltijd: het
    tijdsblok en het deeg. Blijven ze staan, dan gaat hetzelfde er twee keer af,
    want de bestelling telt vanaf nu zelf mee in het verbruik.

    Het deeg staat los van het tijdsblok-pad: een order zonder gekozen blok heeft
    net zo goed deeg vastgehouden.
    """
    location, slot_date, slot_start = slot
    if session_key and location is not None and slot_date is not None and slot_start is not None:
        release_hold(tenant, location, slot_date, slot_start, session_key)
    if dough_holder and fulfilment_date is not None:
        release_cart_dough(
            tenant,
            fulfilment_date,
            dough_holder,
            [(line.product_id, line.quantity) for line in lines if line.product_id is not None],
        )


def _prepare_post_shipping(
    plan: PostPlan | None,
    products: Iterable[Product],
    delivery_date: date | None,
    shipping_address: dict[str, Any] | None,
) -> tuple[date | None, dict[str, Any] | None]:
    """Vul bij post de serverdatum en adresdelen in, na de controle op vers brood."""
    if plan is None:
        return delivery_date, shipping_address
    vers = sorted(p.name for p in products if p.niet_per_post)
    if vers:
        raise ValueError(
            f"{', '.join(vers)} versturen we niet per post. Kies afhalen voor vers brood."
        )
    return plan.verzenddag, adres_met_delen(shipping_address)


def _run_order_aftercare(
    *,
    tenant: Tenant,
    session_key: str | None,
    dough_holder: str | None,
    lines: list[OrderLineInput],
    fulfilment_date: date | None,
    slot: tuple[PickupLocation | None, date | None, time | None],
) -> None:
    """Na de eigen atomic: eerst reserveringen vrijgeven, dan een volle dag melden."""
    _release_soft_holds(
        tenant=tenant,
        session_key=session_key,
        dough_holder=dough_holder,
        lines=lines,
        fulfilment_date=fulfilment_date,
        slot=slot,
    )
    location, slot_date, _ = slot
    if location is not None and slot_date is not None:
        notify_if_day_full(tenant, location, slot_date)


def _ordertaal(
    tenant: Tenant, customer: Customer, language: str, recorded_language: str = ""
) -> str:
    """Taal van de bestelling (COMMIT_49), vóór er iets geschreven wordt.

    Waarheids-contract: een meegegeven klantkeuze moet een vrijgegeven taal van deze tenant
    zijn (anders ``ValueError``, fail-closed). Zonder keuze de opgeslagen klantvoorkeur, en
    anders de tenantstandaard of NL. De taal van een medewerker telt nooit mee.

    ``recorded_language`` (COMMIT_58) is een al vastgelegde taal, zoals die van een vaste
    bestelling: alleen op ondersteuning getoetst, niet opnieuw op vrijgave. Samen met
    ``language`` is een fout.
    """
    from core.language_policy import (
        require_selectable_language,
        require_supported_language,
        resolve_interactive_language,
    )

    if language and recorded_language:
        raise ValueError("language_conflict")
    if recorded_language:
        return require_supported_language(recorded_language)
    if language:
        return require_selectable_language(tenant, language)
    return resolve_interactive_language(tenant, customer.language_preference)


def create_order(
    customer: Customer,
    lines: list[OrderLineInput],
    fulfilment_type: str,
    payment_method: str,
    tenant: Tenant,
    price_category_slug: str = "retail",
    pickup_date: date | None = None,
    delivery_date: date | None = None,
    pickup_location: PickupLocation | None = None,
    pickup_time_start: time | None = None,
    shipping_address: dict[str, Any] | None = None,
    notes: str = "",
    payment_term_days: int | None = None,
    idempotency_key: str | None = None,
    account: CustomerAccount | None = None,
    wants_invoice: bool = False,
    skip_capacity_check: bool = False,
    check_lead_time: bool = True,
    created_via: str = "",
    session_key: str | None = None,
    dough_holder: str | None = None,
    actor: AbstractBaseUser | AnonymousUser | None = None,
    notify_customer: bool = True,
    gift: GiftRedemption | None = None,
    promo: PromoRedemptionInput | None = None,
    language: str = "",
    recorded_language: str = "",
) -> tuple[Order, str]:
    """
    Create an order. Returns (order, plaintext_tracking_token).

    This is the SINGLE entry point for all order creation.
    Prices are fetched server-side from ProductPrice.

    Args:
        customer: The customer placing the order
        lines: List of OrderLineInput with product_id and quantity
        fulfilment_type: "pickup", "delivery", or "counter"
        payment_method: "cod", "mollie", "on_account", or "not_paid"
        price_category_slug: Price category to use (default "retail")
        pickup_date: Required for pickup orders, must be None for delivery
        delivery_date: Required for delivery orders, must be None for pickup
        pickup_location: Required for pickup orders
        shipping_address: Required for delivery orders (dict with address fields)
        notes: Optional order notes
        payment_term_days: Snapshot of account payment terms (for on_account orders)
        check_lead_time: False slaat alleen de besteltermijn per product over (reserveer
            direct: het brood ligt al in de winkel); de kalenderdag blijft gelden.
        created_via: Bron-stempel (``OrderCreatedVia.*`` waarde of leeg). Bepaalt
            vanaf COMMIT_3 of klant- en/of bakker-mail wordt verstuurd.
        notify_customer: False laat de bevestigingsmails bij de directe
            ``pending -> processing``-transitie achterwege (de balie voert een
            bestelling administratief in). Default True = bestaand gedrag; de
            factuur-flow en de statuslog lopen ongewijzigd door.
        gift: Servercontext uit ``prepare_gift_redemption``. De cadeau-eenheid telt
            mee voor beschikbaarheid en capaciteit; binnen de transactie wordt het
            recht gelockt, opnieuw getoetst en aan order en gratis regel gebonden.
            Alleen dan vervalt het minimumbedrag.
        promo: Servercontext uit ``prepare_promo_redemption``; telt mee zoals het
            cadeau, maar de gratis regel komt er alleen boven de drempel en het
            minimumbedrag blijft gelden (docs/features/actiecodes.md).
        language: Taal die de klant zelf koos (webshop, servergeresolved). Leeg voor
            backoffice en kassa: dan de klantvoorkeur (``_ordertaal``).
        recorded_language: Al vastgelegde taal (generator: taal van de vaste bestelling).

    Returns:
        Tuple of (Order, plaintext_tracking_token)

    Raises:
        ValueError: For validation errors
    """
    ordertaal = _ordertaal(tenant, customer, language, recorded_language)
    prepared = prepare_order_lines(
        tenant=tenant,
        lines=lines,
        fulfilment_type=fulfilment_type,
        price_category_slug=price_category_slug,
        pickup_date=pickup_date,
        pickup_location=pickup_location,
        account=account,
        gift=gift,
        promo=promo,
    )
    checked_lines, products = prepared.checked_lines, prepared.products
    price_category, promo = prepared.price_category, prepared.promo

    # Post zonder klantdag: de server zet de verzenddag (docs/features/verzenden-per-post.md).
    plan = post_plan(
        tenant,
        fulfilment_type=fulfilment_type,
        created_via=created_via,
        price_category=price_category,
        account=account,
        products=products.values(),
    )
    delivery_date, shipping_address = _prepare_post_shipping(
        plan, products.values(), delivery_date, shipping_address
    )
    if fulfilment_type == "delivery":
        _validate_delivery(pickup_date, delivery_date, shipping_address)
    # counter: no extra validation needed

    fulfilment_date = _effective_fulfilment_date(fulfilment_type, pickup_date, delivery_date)
    if fulfilment_type == "digital":
        payment_method = ""  # gratis recepten: geen betaalwijze, dus nooit factureerbaar

    # Validate product availability (skip for counter/toonbankverkoop).
    # Een datum is onbeschikbaar als de kalender-dag niet kan OF als een product
    # met een eigen besteltijd-ondergrens de datum te vroeg maakt. De floor geldt
    # alleen voor producten die een ondergrens hebben (fail-closed vangnet voor
    # callers die de webshop-frontend-check overslaan); normale producten houden
    # hun bestaande gedrag (algemene cutoff blijft elders).
    if fulfilment_type != "counter" and fulfilment_date is not None:
        # Bij post gaan alle producten mee op de verzenddag (geen productdagen).
        ensure_products_available(
            tenant,
            products.values(),
            fulfilment_date,
            price_category=price_category,
            account=account,
            is_post=plan is not None,
            check_lead_time=check_lead_time,
        )

    # Validate capacity (skip for counter orders and explicit skip)
    if not skip_capacity_check and fulfilment_type != "counter" and fulfilment_date is not None:
        from products.services.dough_layer import vak_als_plafond_for
        from promotions.services.redemption import promo_capacity_guard

        with promo_capacity_guard(promo):
            _validate_capacity(
                checked_lines,
                products,
                fulfilment_date,
                tenant,
                session_key,
                vak_als_plafond=vak_als_plafond_for(customer),
            )

    # For delivery (not post), fetch the shipping product up front (fail-closed);
    # the free-shipping threshold is checked after the lines exist.
    shipping_product = None
    if fulfilment_type == "delivery" and plan is None:
        shipping_product = _get_shipping_product(tenant)

    is_pickup_with_slot = (
        fulfilment_type == "pickup"
        and pickup_time_start is not None
        and pickup_date is not None
        and pickup_location is not None
    )

    with transaction.atomic():
        if is_pickup_with_slot:
            assert pickup_location is not None and pickup_date is not None
            assert pickup_time_start is not None
            check_slot_capacity(
                tenant, pickup_location, pickup_date, pickup_time_start, session_key
            )
        order, plain_token = create_order_header(
            tenant=tenant,
            customer=customer,
            fulfilment_type=fulfilment_type,
            payment_method=payment_method,
            pickup_date=pickup_date,
            delivery_date=delivery_date,
            pickup_location=pickup_location,
            pickup_time_start=pickup_time_start,
            notes=notes,
            payment_term_days=payment_term_days,
            idempotency_key=idempotency_key,
            wants_invoice=wants_invoice,
            created_via=created_via,
            plan=plan,
        )

        # Apply shipping address if provided
        if shipping_address:
            _apply_shipping_address(order, shipping_address)

        # Fill billing defaults from Customer (fills gaps for all order types)
        _apply_billing_defaults(order, customer)
        order.language = ordertaal
        # Klantwijziging prijst nieuwe producten alleen met korting als die nu gold.
        order.accountkorting_bij_plaatsen = bool(
            account is not None and (account.discount_percentage or 0) > 0
        )

        order.save()

        populate_order_lines(
            order,
            lines,
            prepared,
            tenant=tenant,
            account=account,
            actor=actor,
            gift=gift,
            shipping_product=shipping_product,
            plan=plan,
            fulfilment_type=fulfilment_type,
        )

        from orders.services.order_creation_flow import finalize_order_status

        finalize_order_status(order, payment_method, notify_customer=notify_customer)

    # Buiten de eigen atomic: reserveringen vrijgeven en een volle dag melden.
    # Een caller kan nog een outer atomic hebben.
    slot_hold = (
        (pickup_location, pickup_date, pickup_time_start)
        if is_pickup_with_slot
        else (None, None, None)
    )
    _run_order_aftercare(
        tenant=tenant,
        session_key=session_key,
        dough_holder=dough_holder,
        lines=lines,
        fulfilment_date=fulfilment_date,
        slot=slot_hold,
    )

    return order, plain_token


def create_order_with_capacity_override(
    *,
    allow_override: bool,
    staff_user: AbstractBaseUser | AnonymousUser | None = None,
    request: HttpRequest | None = None,
    **create_kwargs: Any,
) -> tuple[Order, str]:
    """Maak een order aan; laat de balie een cap-botsing bewust doorzetten.

    Waarheids-contract: zonder ``allow_override`` gedraagt dit zich exact als
    ``create_order`` - de ``CapacityError`` propageert naar de caller en er komt
    geen order. Dat is de fail-closed default die de webshop en de herhaalorders
    houden (die roepen deze functie niet eens aan).

    Met ``allow_override`` wordt de order alsnog aangemaakt (``skip_capacity_check``)
    en landt het overschrijden in het activity-log met de exacte producten en
    aantallen. Het log komt uit de ECHTE botsing van de eerste poging, niet uit
    door de client meegestuurde cijfers.

    Twee create-pogingen is veilig: de cap-check draait vóór de transactie, dus
    een geweigerde poging schrijft niets. De tweede poging is alleen nodig in het
    zeldzame override-geval.

    ``staff_user`` en ``request`` zijn puur voor het log (wie, vanaf welk IP) en
    gaan NIET door naar ``create_order``; ``**create_kwargs`` gaat wel onverkort
    door.
    """
    try:
        return create_order(**create_kwargs)
    except CapacityError as exc:
        if not allow_override:
            raise
        order, token = create_order(**create_kwargs, skip_capacity_check=True)
        log_capacity_override(order, exc.problems, actor=staff_user, request=request)
        return order, token


def log_capacity_override(
    order: Order,
    problems: list[CapacityProblem],
    *,
    actor: AbstractBaseUser | AnonymousUser | None = None,
    request: HttpRequest | None = None,
) -> None:
    """Leg vast dat een medewerker bewust boven de productie-cap is gegaan.

    Eén entry per order, met per product wat er gevraagd en wat er beschikbaar
    was. Zo is achteraf te zien hoeveel extra werk er die dag is ingepland en
    door wie.
    """
    from core.services.activity_log import log_activity

    log_activity(
        tenant=order.tenant,
        actor=actor,
        action="capacity_override_used",
        target_type="order",
        target_id=order.pk,
        target_label=order.order_number or f"order {order.pk}",
        changes={
            "producten": [
                {
                    "product_id": p.product_id,
                    "product": p.product_name,
                    "gevraagd": p.requested,
                    "beschikbaar": p.available,
                    "datum": p.fulfilment_date.isoformat(),
                }
                for p in problems
            ]
        },
        request=request,
    )
