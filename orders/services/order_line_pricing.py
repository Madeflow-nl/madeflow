"""Gedeelde prijsresolutie en zuivere bedrag/snapshotberekening voor order en quote."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError

from accounts.models import CustomerAccount
from pricing.utils import quantize_for_display
from products.models import PriceCategory, Product, ProductOption

if TYPE_CHECKING:
    from orders.models import OrderLine


@dataclass(frozen=True)
class LinePricing:
    unit_price: Decimal
    total_price: Decimal
    total_tax: Decimal
    tax_rate: Decimal
    unit_price_incl: Decimal | None
    custom_text_fee_incl: Decimal | None
    selected_options: list[dict[str, Any]]


def _calculate_line_prices(
    price: Decimal,
    quantity: int,
    vat_rate: Decimal,
    display_incl_vat: bool = False,
) -> tuple[Decimal, Decimal, Decimal]:
    """Calculate line prices from product price (always excl BTW).

    Returns (unit_price_excl, total_price_excl, total_tax).
    All amounts rounded to 2 decimal places.

    When display_incl_vat=True (B2C): rounds per-unit incl price first,
    then multiplies by qty. This matches the webshop serializer so the
    order total equals what the customer sees.

    When display_incl_vat=False (B2B): calculates tax over the excl
    line total (qty * unit_excl). Customer sees excl prices.
    """
    from pricing.utils import price_excl_to_incl

    unit_price_excl = price
    cents = Decimal("0.01")

    if display_incl_vat:
        unit_incl = price_excl_to_incl(price, vat_rate)
        total_incl = unit_incl * quantity
        total_tax = (total_incl * vat_rate / (1 + vat_rate)).quantize(cents)
        total_price_excl = total_incl - total_tax
    else:
        total_price_excl = (price * quantity).quantize(cents)
        total_tax = (total_price_excl * vat_rate).quantize(cents)

    return unit_price_excl, total_price_excl, total_tax


def _get_product_price(
    product: Product, price_category: PriceCategory, account: CustomerAccount | None = None
) -> Decimal:
    """Get price for product in given category via resolve_price().

    Checks is_available separately to provide a specific error message.
    Shipping fee products skip derived pricing (categorie-afleiding geldt niet
    voor verzending) en vallen terug op de default-categorie. De persoonlijke
    klantkorting komt eroverheen: de basisprijs altijd (via
    `resolve_price_for_account`), de verzendprijs alleen als de klant de
    verzend-korting-toggle aan heeft.
    """
    from pricing.services import apply_account_discount, resolve_price_for_account
    from products.models import ProductPrice

    # Shipping: direct price lookup only (no derived pricing), with fallback to
    # default category. Matches checkout_config behavior.
    if product.is_shipping_fee:
        shipping_price: Decimal | None = None
        pp = ProductPrice.objects.filter(
            product=product, category=price_category, is_available=True
        ).first()
        if pp:
            shipping_price = pp.price
        elif not price_category.is_default:
            default_cat = PriceCategory.objects.filter(
                tenant=price_category.tenant, is_default=True
            ).first()
            if default_cat:
                pp = ProductPrice.objects.filter(
                    product=product, category=default_cat, is_available=True
                ).first()
                if pp:
                    shipping_price = pp.price
        if shipping_price is not None:
            if account is not None and account.discount_includes_shipping:
                discounted = apply_account_discount(shipping_price, account)
                if discounted is not None:
                    return discounted
            return shipping_price

    else:
        price = resolve_price_for_account(product, price_category, account)
        if price is not None:
            return price

    # Check if there's a price record that's marked unavailable
    lookup_product = product.parent if product.parent_id else product
    has_unavailable = ProductPrice.objects.filter(
        product=lookup_product, category=price_category, is_available=False
    ).exists()
    if has_unavailable:
        raise ValidationError(
            f"Product '{product.name}' is niet beschikbaar voor categorie "
            f"'{price_category.name}'. Pas de beschikbaarheid aan in de backoffice."
        )
    raise ValidationError(
        f"Geen prijs gevonden voor product '{product.name}' in categorie '{price_category.name}'. "
        f"Voeg eerst een prijs toe in de backoffice."
    )


def _resolve_selected_options(
    product: Product,
    selected_option_ids: list[int],
    price_category: PriceCategory,
    account: CustomerAccount | None = None,
    *,
    keuzes: Sequence[tuple[int, int]] | None = None,
    regels: bool = False,
) -> tuple[list[dict[str, Any]], Decimal]:
    """Gekozen keuzes naar snapshot en totale meerprijs (ADR-0025 Regel 4).

    Keuzes komen uit de centrale bron (``products/services/keuzes.py``): ze horen via een
    koppeling bij het product of zijn hoofdproduct. Invoer is ``keuzes`` ``[(keuze_id, aantal)]``
    of het oude ``selected_option_ids`` (elk aantal 1). Returns (snapshot_list, options_total).

    Met ``regels`` gelden min/max/herhaling fail-closed (``valideer_keuzes``); zonder (oud
    protocol, herhaalorders, offline nagestuurde verkoop) vallen onbekende id's weg zoals
    vroeger. Een offline afgerekende verkoop wordt zo nooit geweigerd.

    Prijs per prijscategorie via `resolve_option_adjustment`; `None` (optie uit
    voor deze categorie) -> fail-closed reject, geen stille 0 (ADR-0002 Regel 2).
    Meerprijs x aantal. Als de klant de optie-korting-toggle aan heeft
    (`discount_includes_options`) wordt elke toeslag gekort via `apply_account_discount`;
    de korting landt in zowel de snapshot-prijs als de som.
    """
    from pricing.services import (
        apply_account_discount,
        optiekorting_geldt,
        resolve_option_adjustment,
    )
    from products.services.keuzes import keuzes_op_ids, valideer_keuzes

    gekozen = (
        list(keuzes) if keuzes is not None else [(i, 1) for i in dict.fromkeys(selected_option_ids)]
    )
    # Keuzes zonder regels = offline nagestuurd: overnemen zoals afgerekend, ook als uit gezet.
    momentopname = keuzes is not None and not regels
    if not gekozen and not regels:
        return [], Decimal("0.00")
    if any(aantal < 1 for _id, aantal in gekozen):
        raise ValueError("Een keuze moet minstens één keer gekozen worden.")

    paren: list[tuple[ProductOption, int]]
    if regels:
        paren = [(g.optie, g.aantal) for g in valideer_keuzes(product, price_category, gekozen)]
    else:
        aantal_van: dict[int, int] = {}
        for keuze_id, aantal in gekozen:
            aantal_van[keuze_id] = aantal_van.get(keuze_id, 0) + aantal
        opties = keuzes_op_ids(product.tenant, product, aantal_van, alleen_actief=not momentopname)
        paren = [(o, aantal_van[o.pk]) for o in sorted(opties, key=_optievolgorde)]

    # Bij 100% korting telt het optie-vinkje als aan (gratis is gratis).
    discount_options = optiekorting_geldt(account)

    snapshot: list[dict[str, Any]] = []
    total = Decimal("0.00")
    for opt, aantal in paren:
        adjustment = resolve_option_adjustment(opt, price_category)
        if adjustment is None and momentopname:
            adjustment = opt.price_adjustment
        if adjustment is None:
            raise ValueError(f"Optie '{opt.name}' is niet beschikbaar voor deze prijscategorie.")
        if discount_options:
            discounted = apply_account_discount(adjustment, account)
            if discounted is not None:
                adjustment = discounted
        price_disp = quantize_for_display(adjustment)
        snapshot.append(
            {
                "id": str(opt.id),
                "name": opt.name,
                "price": str(price_disp),
                "lijst_id": opt.lijst_id,
                "lijst": opt.lijst.naam,
                "aantal": aantal,
                "getal": opt.getal,
            }
        )
        total += adjustment * aantal

    return snapshot, total


def _optievolgorde(optie: ProductOption) -> tuple[int, int, str, int]:
    """Lijst-volgorde, dan de volgorde van de keuze; zelfde regels als het model."""
    return (optie.lijst.volgorde, optie.display_order, optie.name, optie.pk)


def _calculate_line_snapshot(
    *,
    price: Decimal,
    options_total: Decimal,
    custom_text_fee: Decimal,
    options_snapshot: list[dict[str, Any]],
    quantity: int,
    vat_rate: Decimal,
    display_incl_vat: bool,
) -> LinePricing:
    unit_price_excl, total_price_excl, total_tax = _calculate_line_prices(
        price=price + options_total + custom_text_fee,
        quantity=quantity,
        vat_rate=vat_rate,
        display_incl_vat=display_incl_vat,
    )

    # Incl-snapshots (ADR-0006 Regel 2): vastleggen wat klant zag op bestelmoment.
    # Voor B2C (display_incl_vat=True): bereken incl-bedragen via canonical helper.
    # Voor B2B: NULL (display valt terug op fallback-formule via property).
    unit_price_incl_snap: Decimal | None = None
    custom_text_fee_incl_snap: Decimal | None = None
    options_snapshot_with_incl = options_snapshot
    if display_incl_vat:
        from pricing.utils import price_excl_to_incl

        unit_price_incl_snap = price_excl_to_incl(price, vat_rate)
        custom_text_fee_incl_snap = (
            price_excl_to_incl(custom_text_fee, vat_rate) if custom_text_fee else Decimal("0.00")
        )
        options_snapshot_with_incl = [
            {
                **opt,
                "price_incl": str(price_excl_to_incl(Decimal(str(opt["price"])), vat_rate)),
            }
            for opt in options_snapshot
        ]

    return LinePricing(
        unit_price_excl,
        total_price_excl,
        total_tax,
        vat_rate,
        unit_price_incl_snap,
        custom_text_fee_incl_snap,
        options_snapshot_with_incl,
    )


def _price_product_line(
    product: Product,
    quantity: int,
    price_category: PriceCategory,
    selected_option_ids: list[int] | None = None,
    custom_text: str | None = None,
    account: CustomerAccount | None = None,
    *,
    keuzes: Sequence[tuple[int, int]] | None = None,
    keuzes_regels: bool = False,
) -> LinePricing:
    if product.is_digitaal:
        # Fail-closed: een recept per mail is altijd gratis, ook met een ingevulde prijs.
        return price_gift_unit(product, price_category)
    price = _get_product_price(product, price_category, account)
    assert product.vat_category is not None  # Validated by _get_product()
    vat_rate = product.vat_category.rate

    # Resolve selected options (server-side price lookup, per prijscategorie)
    options_snapshot, options_total = _resolve_selected_options(
        product,
        selected_option_ids or [],
        price_category,
        account,
        keuzes=keuzes,
        regels=keuzes_regels,
    )

    # Custom-text fee snapshot (Decimal, excl BTW analoog aan unit_price).
    has_custom_text = bool(custom_text and custom_text.strip())
    from pricing.services import tekst_toeslag

    # Bij 100% korting ook de tekst-toeslag nul (gratis is gratis).
    custom_text_fee = tekst_toeslag(product, account) if has_custom_text else Decimal("0.00")

    return _calculate_line_snapshot(
        price=price,
        options_total=options_total,
        custom_text_fee=custom_text_fee,
        options_snapshot=options_snapshot,
        quantity=quantity,
        vat_rate=vat_rate,
        display_incl_vat=price_category.display_incl_vat,
    )


def price_gift_unit(
    product: Product, price_category: PriceCategory, quantity: int = 1
) -> LinePricing:
    """Cadeauregel: basisprijs nul, geen opties of tekst, wel echte btw-stand.

    Quote en orderregelschrijver gebruiken deze ene functie. De regel blijft
    een echte productregel (aantal, product, tarief) zodat productie, pakbon en
    btw-grondslag kloppen; de korting is nooit groter dan de productprijs zelf.
    Standaard één eenheid; een actiecode kan meer stuks geven (``reward_quantity``).
    """
    if quantity < 1:
        raise ValidationError("Een cadeau heeft minstens één stuk.")
    if product.vat_category is None:
        raise ValidationError(f"Product '{product.name}' heeft geen btw-categorie.")
    return _calculate_line_snapshot(
        price=Decimal("0.00"),
        options_total=Decimal("0.00"),
        custom_text_fee=Decimal("0.00"),
        options_snapshot=[],
        quantity=quantity,
        vat_rate=product.vat_category.rate,
        display_incl_vat=price_category.display_incl_vat,
    )


def price_toeslag_unit(
    product: Product, price_category: PriceCategory, bedrag_incl: Decimal
) -> LinePricing:
    """Eén toeslag-eenheid tegen een vast incl-bedrag, nooit met klantkorting.

    Bestellen en wijzigen gebruiken deze ene functie, zodat de toeslag op beide
    paden hetzelfde kost (docs/features/kleine-bestelling-toeslag.md).
    """
    from pricing.utils import incl_to_excl

    if product.vat_category is None:
        raise ValidationError(f"Product '{product.name}' heeft geen btw-categorie.")
    rate = product.vat_category.rate
    return _calculate_line_snapshot(
        price=incl_to_excl(bedrag_incl, rate),
        options_total=Decimal("0.00"),
        custom_text_fee=Decimal("0.00"),
        options_snapshot=[],
        quantity=1,
        vat_rate=rate,
        display_incl_vat=price_category.display_incl_vat,
    )


def stukprijs_incl_bij_bewerken(line: OrderLine, price_incl: Decimal) -> Decimal:
    """De volledige incl-stukprijs van een bestaande regel bij het wijzigen van het aantal.

    Bewerkschermen (tafel, afhaal, backoffice, agent) sturen de getoonde stukprijs
    ``unit_price_incl_vat`` mee. Bij een B2C-regel is dat de incl-snapshot van alleen het
    product (ADR-0006): opties en tekstkosten staan er los naast. Zonder deze stap viel hun
    meerprijs bij elke aantalswijziging weg. Ongewijzigde prijs: exact de stukprijs van het
    bestelmoment (``unit_price`` is excl. en bevat de opties al). Een B2B-regel heeft geen
    incl-snapshot; daar zit alles al in de doorgerekende prijs.
    """
    from pricing.utils import price_excl_to_incl

    if line.unit_price_incl is None:
        return price_incl
    meer_excl = sum(
        (
            Decimal(str(opt.get("price") or "0")) * int(opt.get("aantal") or 1)
            for opt in (line.selected_options or [])
        ),
        Decimal("0"),
    ) + (line.custom_text_fee or Decimal("0"))
    if not meer_excl:
        return price_incl
    rate = line.tax_rate or Decimal("0")
    if price_incl == line.unit_price_incl and line.unit_price:
        return price_excl_to_incl(line.unit_price, rate)
    return price_incl + price_excl_to_incl(meer_excl, rate)
