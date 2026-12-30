"""Verzendquote en verzendregel bij post (docs/features/verzenden-per-post.md).

De server is de waarheid: het quote-endpoint en ``create_order`` gebruiken
dezelfde rekenregel (``bepaal_verzending``) en dezelfde productkeuze
(``verzendproduct_voor_soort``), zodat scherm en order nooit verschillen.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from core.services.bestelproces import shipping_fee_for_display
from orders.services.verzendsoort import (
    Verzending,
    VerzendInstellingen,
    VerzendRegel,
    bepaal_verzending,
)
from pricing.services import apply_account_discount, get_effective_thresholds, resolve_price
from pricing.utils import price_excl_to_incl
from products.models import Product
from products.services.verzendproduct import verzendproduct_voor

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from core.models import Tenant
    from orders.models import Order
    from products.models import PriceCategory

MAX_REGELS = 100
_TERUGVAL: dict[str, tuple[str, ...]] = {
    "brievenbuspakje": ("brievenbuspakje", "pakket", "bezorgen"),
    "pakket": ("pakket", "bezorgen"),
}


@dataclass(frozen=True)
class Verzendquote:
    """Wat de browser toont: soort, prijs (None = gratis of ophalen) en de reden.

    ``prijs`` is het totaal voor alle pakketten (``verzending.pakketten``),
    ``prijs_per_pakket`` de prijs van één pakket (gelijk aan ``prijs`` bij één pakket).
    """

    verzending: Verzending
    prijs: Decimal | None
    nog_tot_gratis: Decimal | None
    prijs_per_pakket: Decimal | None = None


def verzendregel(product: Product, aantal: int) -> VerzendRegel:
    """Rekenregel-invoer voor één mandregel; een variant zonder eigen waarde erft van de ouder."""
    ouder = product.parent if product.parent_id else None
    per_pakje = product.brievenbus_per_pakje
    gewicht = product.weight_grams
    if ouder is not None:
        per_pakje = per_pakje if per_pakje is not None else ouder.brievenbus_per_pakje
        gewicht = gewicht if gewicht is not None else ouder.weight_grams
    return VerzendRegel(naam=product.name, aantal=aantal, per_pakje=per_pakje, gewicht_gram=gewicht)


def verzendproduct_voor_soort(tenant: Tenant, soort: str) -> Product:
    """Verzendproduct voor de soort, met terugval brievenbuspakje -> pakket -> bezorgen.

    Zo blijft post met één verzendprijs werken zolang de bakker alleen het
    bezorgen-product heeft. Niets gevonden: ``ValueError`` (fail-closed).
    """
    for kandidaat in _TERUGVAL.get(soort, (soort,)):
        product = verzendproduct_voor(tenant, kandidaat)
        if product is not None:
            return product
    raise ValueError("No active shipping fee product configured")


def post_verzendproduct(
    order: Order, tenant: Tenant, drempel_incl: Decimal | None
) -> tuple[Product | None, int]:
    """Kies de verzending van een post-order uit de echte orderregels en zet ``shipping_method``.

    Geeft het verzendproduct en het aantal (pakketten op gewicht, anders 1): de
    verzendregel krijgt dat aantal. ``(None, 0)`` als verzenden gratis is (boven de
    drempel). Rekent opnieuw, dus een quote of client-veld telt nooit.
    """
    # audit: geen gebruikersactie - onderdeel van create_order
    regels = [
        line
        for line in order.lines.select_related("product__parent")
        if line.product is not None
        and not line.product.is_shipping_fee
        and not line.product.is_digitaal  # recept gaat per mail, niet in het pakket
    ]
    subtotaal = sum(
        ((line.total_price or Decimal("0")) + (line.total_tax or Decimal("0")) for line in regels),
        Decimal("0"),
    )
    verzending = bepaal_verzending(
        [verzendregel(line.product, line.quantity) for line in regels if line.product],
        VerzendInstellingen.van_tenant(tenant),
        fulfilment_type="delivery",
        subtotaal_incl=subtotaal,
        drempel_incl=drempel_incl,
    )
    assert verzending.soort is not None
    order.shipping_method = verzending.soort
    order.save(update_fields=["shipping_method"])
    if verzending.gratis:
        return None, 0
    return verzendproduct_voor_soort(tenant, verzending.soort), verzending.pakketten


def post_vanaf(
    tenant: Tenant, price_category: PriceCategory | None, account: CustomerAccount | None
) -> Decimal | None:
    """Laagste tarief per post (pakket, of brievenbuspakje als dat aan staat).

    Voor de tegel Bezorgen ("Per post, vanaf € x") en de voetregel van het vaste
    mandje, zolang de quote van het mandje er nog niet is. Zelfde productkeuze
    (``verzendproduct_voor_soort``) en prijsbasis (``shipping_fee_for_display``)
    als ``verzendquote`` en ``post_verzendproduct``, dus nooit een ander bedrag
    dan de order. ``None`` als er geen post-tarief is; nooit een verzonnen bedrag.
    """
    # audit: geen gebruikersactie - readonly berekening voor winkel en checkout
    soorten = ["pakket", "brievenbuspakje"] if tenant.brievenbuspakje_aan else ["pakket"]
    prijzen: list[Decimal] = []
    for soort in soorten:
        try:
            product = verzendproduct_voor_soort(tenant, soort)
        except ValueError:
            continue
        fee = shipping_fee_for_display(tenant, price_category, account, product.shipping_kind)
        if fee is not None:
            prijzen.append(fee.price)
    return min(prijzen) if prijzen else None


def _mandproducten(tenant: Tenant, regels: Sequence[tuple[int, int]]) -> dict[int, Product]:
    """Producten van de mand in één query; onbekend, inactief of verzendproduct = fout."""
    if not regels or len(regels) > MAX_REGELS:
        raise ValueError("De mand is leeg of te groot.")
    if any(aantal <= 0 for _pid, aantal in regels):
        raise ValueError("Aantal moet positief zijn.")
    ids = {pid for pid, _aantal in regels}
    producten = {
        p.pk: p
        for p in Product.objects.for_tenant(tenant)
        .filter(pk__in=ids, is_active=True, is_shipping_fee=False)
        .select_related("parent", "vat_category")
        .prefetch_related("prices", "parent__prices")
    }
    if set(producten) != ids:
        raise ValueError("Een product in de mand is niet (meer) te koop.")
    return producten


def _subtotaal_incl(
    producten: dict[int, Product],
    regels: Iterable[tuple[int, int]],
    price_category: PriceCategory | None,
    account: CustomerAccount | None,
) -> Decimal:
    """Subtotaal incl btw zonder N+1 (prijzen uit de prefetch); opties tellen hier niet."""
    totaal = Decimal("0")
    for pid, aantal in regels:
        product = producten[pid]
        excl = resolve_price(product, price_category) if price_category else None
        excl = apply_account_discount(excl, account) if excl is not None else None
        rate = product.vat_category.rate if product.vat_category else Decimal("0")
        totaal += price_excl_to_incl(excl or Decimal("0"), rate) * aantal
    return totaal


def verzendquote(
    tenant: Tenant,
    regels: Sequence[tuple[int, int]],
    price_category: PriceCategory | None,
    account: CustomerAccount | None,
    fulfilment_type: str,
    gratis_regels: Sequence[tuple[int, int]] = (),
) -> Verzendquote:
    """Verzending van een mand: (product-id, aantal)-paren, tenant-gescoped, fail-closed.

    ``gratis_regels`` (de cadeauzak van een actiecode, docs/features/actiecodes.md) tellen
    mee voor de verzendsoort (aantal en gewicht), nooit voor het subtotaal: hun bedrag is 0,
    net als in ``post_verzendproduct``.
    """
    # audit: geen gebruikersactie - readonly berekening voor mand en checkout
    producten = _mandproducten(tenant, [*regels, *gratis_regels])
    # Een recept (digitaal) gaat per mail: geen gewicht, geen brievenbusregel, geen bedrag.
    regels = [(pid, n) for pid, n in regels if not producten[pid].is_digitaal]
    gratis_regels = [(pid, n) for pid, n in gratis_regels if not producten[pid].is_digitaal]
    subtotaal = _subtotaal_incl(producten, regels, price_category, account)
    drempel = get_effective_thresholds(
        tenant=tenant, price_category=price_category, account=account
    ).free_shipping_threshold
    verzending = bepaal_verzending(
        [verzendregel(producten[pid], aantal) for pid, aantal in [*regels, *gratis_regels]],
        VerzendInstellingen.van_tenant(tenant),
        fulfilment_type=fulfilment_type,
        subtotaal_incl=subtotaal,
        drempel_incl=drempel,
    )
    prijs: Decimal | None = None
    per_pakket: Decimal | None = None
    if verzending.soort is not None and not verzending.gratis:
        product = verzendproduct_voor_soort(tenant, verzending.soort)
        fee = shipping_fee_for_display(tenant, price_category, account, product.shipping_kind)
        if fee is not None:
            per_pakket = fee.price
            prijs = fee.totaal(verzending.pakketten)
    nog = drempel - subtotaal if drempel is not None and subtotaal < drempel else None
    return Verzendquote(
        verzending=verzending, prijs=prijs, nog_tot_gratis=nog, prijs_per_pakket=per_pakket
    )
