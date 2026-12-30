"""Productregels die voor elke bestelling gelden, ongeacht het pad.

Eén bron voor de vraag "mag dit product op deze dag besteld worden": de checkout
(``order_create``) en het wijzigpad van de klant (``order_edit``) roepen dezelfde
functie aan, zodat een klant via het wijzigen geen product kan toevoegen dat de
checkout zou weigeren (BakteamROOD okt 2026, B3).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime
from typing import TYPE_CHECKING

from django.utils import timezone
from django.utils.translation import gettext, gettext_noop

from orders.services.cutoff import is_pickup_date_too_early
from pricing.services import get_effective_cutoff

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from core.models import Tenant
    from orders.models import Order
    from products.models import PriceCategory, Product

# Zelfde msgid als de checkout (``OrderCreateSerializer._validate_no_kassa_only_products``).
KASSA_ONLY_MELDING = gettext_noop("Een of meer producten zijn alleen aan de kassa verkrijgbaar.")


def ensure_customer_products_allowed(
    tenant: Tenant, product_ids: Iterable[int], payment_method: str
) -> None:
    """Weiger nieuwe producten die de checkout een klant niet laat bestellen.

    Contract: een product dat alleen aan de kassa verkrijgbaar is (``kassa_only``) of
    een workshop die niet vooraf betaald wordt (``boeking_betaalfout`` met
    *payment_method*) geeft een ``ValueError`` met de klanttekst. Voor elk klantpad
    dat er een product bij zet: bestelling wijzigen, extra regel en wijziging van een
    vaste bestelling (M-07, POS-4). Tenant-scoped; lege lijst = niets te doen.
    """
    from orders.services.boeking import boeking_betaalfout
    from products.models import Product

    ids = list(product_ids)
    if not ids:
        return
    if Product.objects.for_tenant(tenant).filter(pk__in=ids).kassa_only().exists():
        raise ValueError(gettext(KASSA_ONLY_MELDING))
    melding = boeking_betaalfout(tenant, ids, payment_method)
    if melding:
        raise ValueError(melding)


def ensure_products_available(
    tenant: Tenant,
    products: Iterable[Product],
    fulfilment_date: date,
    *,
    price_category: PriceCategory | None,
    account: CustomerAccount | None,
    is_post: bool,
    now: datetime | None = None,
    check_lead_time: bool = True,
) -> None:
    """Weiger producten die op ``fulfilment_date`` niet besteld kunnen worden.

    Contract: een product valt af als de kalenderdag niet kan
    (``is_available_on``; niet bij post, daar gaat alles mee op de verzenddag) of
    als het een eigen besteltijd-ondergrens heeft die de datum te vroeg maakt.
    De algemene cutoff blijft elders. ``check_lead_time=False`` slaat alleen de
    besteltijd-ondergrens over (balie, of doorvoeren na een al betaalde wijziging). Raise ``ValueError`` met de namen van alle
    afgevallen producten; anders niets.
    """
    now = now or timezone.localtime()
    cutoff = get_effective_cutoff(tenant, price_category, account)
    unavailable: list[str] = []
    for product in products:
        if not is_post and not product.is_available_on(fulfilment_date):
            unavailable.append(product.name)
            continue
        product_min = product.effective_min_order_cutoff_days() if check_lead_time else None
        if product_min is not None and is_pickup_date_too_early(
            fulfilment_date, now, cutoff.cutoff_time, cutoff.order_cutoff_days, product_min
        ):
            unavailable.append(product.name)
    if unavailable:
        names = ", ".join(unavailable)
        raise ValueError(f"Niet beschikbaar op {fulfilment_date.strftime('%d-%m-%Y')}: {names}")


def ensure_customer_edit_allowed(
    order: Order, new_lines: list[tuple[int, int]], *, cutoff_exempt: bool = False
) -> None:
    """Toets een klantwijziging aan dezelfde productregels als de checkout.

    Contract: alleen producten die NIEUW op de bestelling komen moeten op de
    besteldag beschikbaar zijn (``ensure_products_available``); een regel die er
    al stond mag de klant aanpassen of weghalen, ook als het product inmiddels
    niet meer kan. De workshopregels (``boeking_mengfout``/``boeking_betaalfout``)
    gelden voor de hele nieuwe set. Raise ``ValueError`` met de klanttekst.
    Toonbank- en datumloze bestellingen: alleen de workshopregels.
    ``cutoff_exempt`` (balie, of de wijziging is al betaald) slaat de
    besteltijd-ondergrens over: die klok mag een betaalde wijziging niet laten stranden.
    """
    from accounts.utils import account_for_customer
    from orders.services.boeking import boeking_betaalfout, boeking_mengfout
    from products.models import PriceCategory, Product

    product_ids = [pid for pid, _qty in new_lines]
    melding = boeking_mengfout(order.tenant, product_ids) or boeking_betaalfout(
        order.tenant, product_ids, order.payment_method
    )
    if melding:
        raise ValueError(melding)

    bestaand = set(order.lines.values_list("product_id", flat=True))
    nieuw = [pid for pid in product_ids if pid not in bestaand]
    ensure_customer_products_allowed(order.tenant, nieuw, order.payment_method)
    if nieuw and order.shipping_method:
        _weiger_vers_per_post(order, nieuw)
    fulfilment_date = order.fulfilment_date
    if not nieuw or order.fulfilment_type == "counter" or fulfilment_date is None:
        return
    category = getattr(order.customer, "price_category", None)
    if category is None:
        category = PriceCategory.objects.for_tenant(order.tenant).filter(is_default=True).first()
    products = (
        Product.objects.for_tenant(order.tenant).select_related("parent").filter(pk__in=nieuw)
    )
    ensure_products_available(
        order.tenant,
        products,
        fulfilment_date,
        price_category=category,
        account=account_for_customer(order.customer) if order.customer else None,
        is_post=bool(order.shipping_method),
        check_lead_time=not cutoff_exempt,
    )


def _weiger_vers_per_post(order: Order, nieuw: list[int]) -> None:
    """Vers brood (``niet_per_post``) komt er op een postbestelling niet bij.

    Zelfde regel en tekst als de checkout (``order_create._prepare_post_shipping``);
    een variant volgt zijn hoofdproduct. Raise ``ValueError`` met de klanttekst.
    """
    from products.models import Product

    producten = (
        Product.objects.for_tenant(order.tenant).select_related("parent").filter(pk__in=nieuw)
    )
    vers = sorted(
        p.name
        for p in producten
        if p.niet_per_post or (p.parent is not None and p.parent.niet_per_post)
    )
    if vers:
        raise ValueError(
            f"{', '.join(vers)} versturen we niet per post. Kies afhalen voor vers brood."
        )
