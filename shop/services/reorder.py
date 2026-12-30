"""Reorder service: bouw cart-items uit een bestaande order.

Wordt gebruikt door alle reorder-entry-points (confirmation, account-bestellingen,
producten-pagina via ?reorder=). Generiek bedoeld zodat Spoor 2 (auto-herhalende
bestellingen) dezelfde service kan hergebruiken.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal
from typing import Any
from urllib.parse import quote

from django.db.models import Exists, OuterRef, QuerySet

from accounts.utils import account_for_customer
from core.logging import get_logger
from gifts.models import GiftCampaign
from orders.models import Order, OrderLine
from pricing.services import resolve_price_for_account

CENT = Decimal("0.01")

logger = get_logger(__name__)


def with_reorder_data(lines: QuerySet[OrderLine], tenant_id: int) -> QuerySet[OrderLine]:
    """Orderregels met alles wat ``build_cart_items_from_order`` per regel leest."""
    return lines.select_related(
        "product", "product__vat_category", "gift_grant", "promo_redemption"
    ).annotate(
        is_gift_product=Exists(
            GiftCampaign.objects.filter(tenant_id=tenant_id, product_id=OuterRef("product_id"))
        )
    )


def build_cart_items_from_order(
    order: Order,
    *,
    price_lookup: dict[int, Decimal] | None = None,
    account: Any = None,
    lines: Iterable[Any] | None = None,  # OrderLine met de annotatie is_gift_product
) -> tuple[list[dict[str, Any]], int]:
    """Bouw cart-items uit een order, klaar voor localStorage 'cart'.

    Cart-shape (9 keys) is de "rijke" shape die ``static/js/webshop/checkout.js``
    leest: ``product_id``, ``cart_key``, ``name``, ``price`` (incl BTW, str),
    ``quantity``, ``image``, ``selected_option_ids``, ``options_display``,
    ``options_total``.

    Prijs is **huidig** (niet historisch). Skipt lines waar ``product.is_active``
    False is (incl. archived producten) of waar geen huidige prijs gevonden
    wordt. Shipping-fee regels worden weggelaten.

    ``price_lookup`` is een optionele ``{product_id: excl_btw_prijs}`` map die
    callers kunnen meegeven om N+1 queries op ``resolve_price`` te vermijden
    bij het renderen van meerdere orders (bv. ``/account/bestellingen/``).
    Indien gegeven: missing product_id = skip. Indien None: fallback naar
    ``resolve_price`` per line.

    ``account``: het klantaccount, voor de tekst-toeslag en opties bij 100% korting
    (gratis is gratis, ``pricing.services``). Zonder ``price_lookup`` haalt de service
    het zelf op; een caller met ``price_lookup`` geeft het mee (geen N+1).

    ``lines``: de regels van deze order, al opgehaald via ``with_reorder_data`` (een lijst
    met veel bestellingen haalt ze zo in één query op). None = de service haalt ze op.

    Returnt ``(cart_items, skipped_count)``. ``skipped_count`` is het aantal
    weggevallen regels (gedeactiveerd, archived, geen huidige prijs of een
    betaald stuk van een cadeauproduct).

    Recept (``is_digitaal``): gratis, aantal 1, met ``is_digitaal`` zodat de
    checkout weet dat het per mail gaat (docs/features/digitale-download.md).

    Cadeau (spec 26): de gratis cadeauregel valt stil weg, en een cadeauproduct
    (``GiftCampaign.product``, alleen via code/token te krijgen) komt nooit in het
    mandje, ook niet als betaalde regel. Regels met dezelfde ``cart_key``
    (product, opties, tekst) worden één mandregel met opgeteld aantal tegen de
    actuele gewone prijs; het mandje kent per sleutel maar één regel.

    Service is **object-niveau**: geen tenant-scoping. Caller is
    verantwoordelijk voor permission- en tenant-checks op de order.
    """
    price_category = order.customer.price_category
    # Persoonlijke klantkorting alleen nodig op het fallback-pad: als de caller een
    # `price_lookup` meegeeft (bv. de bestellingen-lijst) zit de korting daar al in,
    # en zou een account_for_customer-call hier een N+1 per order veroorzaken.
    if account is None and price_lookup is None:
        account = account_for_customer(order.customer)
    cart_items: list[dict[str, Any]] = []
    skipped_count = 0
    skipped: list[dict[str, Any]] = []

    rows: Iterable[Any] = (
        with_reorder_data(order.lines.all(), order.tenant_id) if lines is None else lines
    )
    by_key: dict[str, dict[str, Any]] = {}
    for line in rows:
        product = line.product
        if product is None:
            continue  # vrije regel (los bedrag) is geen catalogusproduct, niet herbestelbaar
        if getattr(line, "gift_grant", None) is not None:
            continue  # cadeauregel: nooit opnieuw gratis of als los product in het mandje
        if getattr(line, "promo_redemption", None) is not None:
            continue  # actiecode-cadeau: idem (docs/features/actiecodes.md)
        if product.is_shipping_fee:
            continue
        if line.is_gift_product:
            skipped_count += 1  # een extra cadeaubroodje is niet te bestellen
            skipped.append({"product_id": product.id, "reason": "gift_product"})
            continue
        if not product.is_active:
            skipped_count += 1
            skipped.append({"product_id": product.id, "reason": "inactive"})
            continue
        if product.is_digitaal:
            # Recept per mail: altijd gratis en één per mandje, geen prijsrij nodig;
            # zonder pdf staat het niet in de winkel, dus ook niet in het mandje.
            if not product.download_bestand:
                skipped_count += 1
                skipped.append({"product_id": product.id, "reason": "no_pdf"})
                continue
            item = {
                **_build_item(line, product, Decimal("0"), account),
                "quantity": 1,
                "is_digitaal": True,
            }
            if item["cart_key"] not in by_key:
                by_key[item["cart_key"]] = item
                cart_items.append(item)
            continue
        if price_lookup is not None:
            excl_price = price_lookup.get(product.id)
        else:
            excl_price = resolve_price_for_account(product, price_category, account)
        if excl_price is None:
            skipped_count += 1
            skipped.append({"product_id": product.id, "reason": "no_price"})
            continue
        item = _build_item(line, product, excl_price, account)
        merged = by_key.get(item["cart_key"])
        if merged is None:
            by_key[item["cart_key"]] = item
            cart_items.append(item)
        else:
            merged["quantity"] += item["quantity"]

    # Beslispunt-log: waarom een herbestelling minder regels heeft dan de
    # originele order. Geen PII (alleen product-id + reden); tenant + request-id
    # komen gratis via de logging-filter (core/request_id.py).
    if skipped:
        logger.info(
            "reorder_lines_skipped",
            order_id=order.id,
            skipped_count=skipped_count,
            skipped=skipped,
        )

    return cart_items, skipped_count


def _build_item(
    line: Any, product: Any, excl_price: Decimal, account: Any = None
) -> dict[str, Any]:
    """Bouw één cart-item dict in de 9-key shape die checkout.js verwacht.

    Custom-text (tekst-op-product): wordt gekopieerd uit ``line.custom_text``
    indien (1) het product op dit moment nog ``allows_custom_text=True`` heeft
    en (2) de tekst binnen ``effective_custom_text_max_chars`` past. Anders
    wordt de tekst silent gestript -- de cart-line zelf blijft (geen reorder-
    weigering). Fee is **huidig** (niet historisch), conform de service-
    afspraak dat prijs altijd live uit ``Product.custom_text_fee`` komt, via
    ``tekst_toeslag``: bij 100% korting nul. Dan ook de opties nul (de snapshotprijs is
    historisch), zodat het mandje rekent zoals de checkout ("gratis is gratis").
    """
    from pricing.services import tekst_toeslag, volle_korting

    rate = product.vat_category.rate if product.vat_category else Decimal("0")
    incl_price = (excl_price * (1 + rate)).quantize(CENT)
    options = line.selected_options or []
    option_ids = sorted(opt.get("id") for opt in options if opt.get("id"))

    # Custom-text: kopieer alleen als product het nog toestaat en tekst past.
    custom_text: str | None = None
    custom_text_fee = Decimal("0.00")
    line_text = (line.custom_text or "").strip()
    if line_text and product.allows_custom_text:
        max_chars = product.effective_custom_text_max_chars()
        if len(line_text) <= max_chars:
            custom_text = line_text
            custom_text_fee = tekst_toeslag(product, account).quantize(CENT)

    text_key = f"|t={quote(custom_text, safe='')}" if custom_text else ""
    base_key = (
        f"{line.product_id}:{','.join(str(i) for i in option_ids)}"
        if option_ids
        else str(line.product_id)
    )
    cart_key = f"{base_key}{text_key}"

    name = f"{product.name} – {product.variant_name}" if product.variant_name else product.name
    # Meerprijs x aantal (ADR-0025); oude regels hebben geen aantal en tellen één keer.
    options_total = sum(
        (Decimal(opt.get("price", "0")) * int(opt.get("aantal") or 1) for opt in options),
        Decimal("0"),
    ).quantize(CENT)
    if volle_korting(account):
        options_total = Decimal("0.00")
    return {
        "product_id": line.product_id,
        "cart_key": cart_key,
        "name": name,
        "price": str(incl_price),
        "quantity": line.quantity,
        "image": product.image_small_url,
        "selected_option_ids": option_ids,
        "options_display": ", ".join(opt.get("name", "") for opt in options),
        "options_total": str(options_total),
        "custom_text": custom_text,
        "custom_text_fee": str(custom_text_fee),
    }
