"""Toeslag kleine bestelling (docs/features/kleine-bestelling-toeslag.md).

Een bezorgbestelling met minder stuks dan de grens van het klantaccount krijgt één
regel "Toeslag kleine bestelling" tegen het vaste bedrag van dat account. De server
is leidend: de webshop toont alleen wat deze module rekent.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal
from typing import TYPE_CHECKING, NamedTuple

from accounts.models import CustomerAccount
from orders.models import Order, OrderLine
from orders.services.order_line_pricing import price_toeslag_unit
from orders.services.order_line_writer import _write_priced_line
from pricing.utils import incl_to_excl
from products.models import PriceCategory, Product
from products.services.verzendproduct import TOESLAG_SOORT, ensure_toeslagproduct

if TYPE_CHECKING:
    from core.models import Tenant


class ToeslagInstelling(NamedTuple):
    """Grens in stuks en bedrag incl. btw, allebei geldig ingevuld."""

    grens: int
    bedrag_incl: Decimal


def toeslag_instelling(account: CustomerAccount | None) -> ToeslagInstelling | None:
    """De toeslag van dit account, of ``None`` als hij niet volledig is ingesteld.

    Fail-closed: grens onder 1, bedrag van 0 of minder, of één van beide leeg
    betekent geen toeslag (ook als de buitendeur ooit iets doorlaat).
    """
    if account is None:
        return None
    grens = account.small_order_threshold
    bedrag = account.small_order_fee
    if grens is None or bedrag is None or grens < 1 or bedrag <= Decimal("0"):
        return None
    return ToeslagInstelling(grens, bedrag)


def toeslag_voor_weergave(
    tenant: Tenant, account: CustomerAccount | None, price_category: PriceCategory | None
) -> dict[str, object] | None:
    """Grens, bedrag en btw voor de checkout-config, of ``None`` zonder toeslag.

    Het bedrag staat op dezelfde basis als de productprijzen: incl. btw waar de
    prijscategorie incl toont, anders excl (zoals de bezorgkosten). De browser
    toont dit alleen; ``voeg_toeslag_toe`` rekent bij bestellen zelf. Een account
    van een andere bakkerij dan het request: ``None`` (fail-closed).
    """
    instelling = toeslag_instelling(account)
    if instelling is None or account is None or account.tenant_id != tenant.pk:
        return None
    product = ensure_toeslagproduct(tenant)
    rate = product.vat_category.rate if product.vat_category else Decimal("0")
    bedrag = instelling.bedrag_incl
    if price_category is not None and not price_category.display_incl_vat:
        bedrag = incl_to_excl(bedrag, rate).quantize(Decimal("0.01"))
    return {"grens": instelling.grens, "bedrag": str(bedrag), "vat_rate": f"{rate * 100:.2f}"}


def toeslag_regel_schatting(
    account: CustomerAccount | None, stuks: int, *, incl_vat: bool
) -> tuple[str, Decimal] | None:
    """Naam en bedrag van de toeslag voor een geschatte bezorgorder, of ``None``.

    Voor het overzicht van een vaste bestelling: dezelfde regel als ``voeg_toeslag_toe``
    straks op de echte bestelling zet. Bedrag incl. of excl. zoals de klant kijkt.
    """
    instelling = toeslag_instelling(account)
    if instelling is None or account is None or stuks >= instelling.grens:
        return None
    product = ensure_toeslagproduct(account.tenant)
    bedrag = instelling.bedrag_incl
    if not incl_vat and product.vat_category is not None:
        bedrag = incl_to_excl(bedrag, product.vat_category.rate).quantize(Decimal("0.01"))
    return product.name, bedrag


def tel_stuks(regels: Iterable[OrderLine]) -> int:
    """Som van de aantallen, zonder verzendregels (bezorgkosten, post, toeslag)."""
    return sum(
        regel.quantity
        for regel in regels
        if not (regel.product is not None and regel.product.is_shipping_fee)
    )


def voeg_toeslag_toe(
    order: Order,
    account: CustomerAccount | None,
    price_category: PriceCategory,
    *,
    bezorgen: bool,
) -> OrderLine | None:
    """Zet de toeslagregel op een nieuwe order als die onder de grens zit.

    Contract: alleen bij bezorgen (niet afhalen, niet post); stuks volgens
    ``tel_stuks``; precies op de grens is geen toeslag. Het bedrag krijgt nooit
    klantkorting. Een account van een andere bakkerij is een ``ValueError``.
    """
    # audit: geen gebruikersactie - onderdeel van order aanmaken (al gelogd)
    instelling = toeslag_instelling(account)
    if not bezorgen or instelling is None or account is None:
        return None
    if account.tenant_id != order.tenant_id:
        raise ValueError("Klantaccount hoort niet bij deze bakkerij.")
    if tel_stuks(order.lines.select_related("product")) >= instelling.grens:
        return None
    product = ensure_toeslagproduct(order.tenant)
    priced = price_toeslag_unit(product, price_category, instelling.bedrag_incl)
    return _write_priced_line(order, product, 1, priced, None)


def herreken_toeslag(order: Order) -> bool:
    """Zet de toeslagregel van een bestaande order goed na een wijziging; True bij een wijziging.

    Contract: dezelfde regel als bij bestellen (bezorgen, niet post, minstens één maar
    minder stuks dan de grens van het klantaccount van dezelfde bakkerij). Nodig en
    aanwezig: ongemoeid (ook de prijs). Nodig en weg: één regel tegen het accountbedrag,
    zonder korting. Niet nodig: weg. Zonder prijscategorie komt er geen regel bij.
    Online vooruitbetaald: niets (zie ``normaliseer_klantregels``).
    Telt de totalen niet opnieuw; dat doet de aanroeper.
    """
    # audit: geen gebruikersactie - onderdeel van een wijziging die de aanroeper logt
    from accounts.utils import account_for_customer
    from orders.services.prepaid_edit import is_online_prepaid

    if is_online_prepaid(order):
        return False
    regels = list(order.lines.select_related("product"))
    toeslag = [r for r in regels if r.product and r.product.shipping_kind == TOESLAG_SOORT]
    account = account_for_customer(order.customer) if order.customer else None
    instelling = toeslag_instelling(account)
    stuks = tel_stuks(regels)
    nodig = (
        order.fulfilment_type == "delivery"
        and not order.shipping_method
        and instelling is not None
        and account is not None
        and account.tenant_id == order.tenant_id
        and 0 < stuks < instelling.grens
    )
    if not nodig or toeslag:
        overbodig = toeslag if not nodig else toeslag[1:]
        for regel in overbodig:
            regel.delete()
        return bool(overbodig)
    category = getattr(order.customer, "price_category", None)
    if category is None or instelling is None:
        return False
    product = ensure_toeslagproduct(order.tenant)
    priced = price_toeslag_unit(product, category, instelling.bedrag_incl)
    _write_priced_line(order, product, 1, priced, None)
    return True


def normaliseer_klantregels(
    order: Order, new_lines: list[tuple[int, int]]
) -> list[tuple[int, int]]:
    """De regels van een klantwijziging, met de verzendregels zoals de server ze wil.

    Contract: de klant beheert nooit verzendregels. Elke ingestuurde regel met een
    verzendproduct valt weg; de bezorgkosten- en postregels die al op de order
    staan komen er ongewijzigd weer bij (behalve het aantal pakketten van een
    onbetaalde post-order, zie ``pakket_herrekening``); de toeslag (aantal 1) alleen bij bezorgen
    onder de grens van het klantaccount. Online vooruitbetaald (Mollie, bitcoin):
    de toeslag blijft zoals hij is, want terugbetalen kan niet en een lager totaal
    wordt geweigerd (koude blik ronde 2). Zonder producten blijft er niets over
    (geen bestelling met alleen kosten, zoals vóór deze regel). Idempotent, zodat
    elke laag hem mag aanroepen.
    """
    # audit: geen gebruikersactie - de wijziging zelf wordt per regel gelogd (order_edit)
    from accounts.utils import account_for_customer
    from orders.services.prepaid_edit import is_online_prepaid

    vast = is_online_prepaid(order)
    verzend = set(
        Product.objects.for_tenant(order.tenant)
        .filter(pk__in=[pid for pid, _qty in new_lines], is_shipping_fee=True)
        .values_list("pk", flat=True)
    )
    regels = [(pid, qty) for pid, qty in new_lines if pid not in verzend]
    if not regels:
        return []
    regels += _bestaande_verzendregels(order, vast)
    if vast or order.shipping_method:
        # Post krijgt nooit een toeslag; het aantal pakketten volgt het nieuwe gewicht
        # zolang de order nog niets betaald heeft (docs/features/verzenden-per-post.md).
        # Voor een andere order geeft klantregels_met_pakketten de regels ongewijzigd.
        from orders.services.pakket_herrekening import klantregels_met_pakketten

        return klantregels_met_pakketten(order, regels)
    account = account_for_customer(order.customer) if order.customer else None
    instelling = toeslag_instelling(account)
    bezorgen = order.fulfilment_type == "delivery" and not order.shipping_method
    if (
        bezorgen
        and instelling is not None
        and account is not None
        and account.tenant_id == order.tenant_id
        and sum(qty for pid, qty in new_lines if pid not in verzend) < instelling.grens
    ):
        regels.append((ensure_toeslagproduct(order.tenant).pk, 1))
    return regels


def _bestaande_verzendregels(order: Order, vast: bool) -> list[tuple[int, int]]:
    """De verzendregels die al op de order staan; de toeslag alleen als hij vast staat."""
    return [
        (regel.product.pk, regel.quantity)
        for regel in order.lines.select_related("product")
        if regel.product is not None
        and regel.product.is_shipping_fee
        and (vast or regel.product.shipping_kind != TOESLAG_SOORT)
    ]


def toeslag_prijs_excl(product: Product, account: CustomerAccount | None) -> Decimal:
    """Excl-prijs van een nieuwe toeslagregel bij een klantwijziging (fail-closed).

    Zelfde omrekening als ``price_toeslag_unit``, zodat bestellen en wijzigen
    hetzelfde kosten. Zonder geldige instelling: ``ValueError``.
    """
    instelling = toeslag_instelling(account)
    if instelling is None or product.vat_category is None:
        raise ValueError("Deze bestelling heeft geen toeslag kleine bestelling.")
    return incl_to_excl(instelling.bedrag_incl, product.vat_category.rate)
