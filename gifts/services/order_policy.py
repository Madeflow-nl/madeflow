"""Cadeauorderbeleid voor wijzigen (MVP van spec 27).

Een bestelling met een verzilverd cadeau (``GiftGrant.order``) is geen gewone
bestelling meer: het gratis broodje is precies één stuk voor EUR 0, gebonden aan
één orderregel (``GiftGrant.order_line``, ``PROTECT``). Elk pad dat regels
herberekent of vervangt kan die binding breken of de korting verdubbelen.

Daarom, fail-closed in de service (de buitendeur herhaalt dit met een nette 400):

- De klant wijzigt de regels van een cadeauorder niet zelf, ook niet via een
  wijzigingsbetaling. Afhaaldatum en afhaalpunt blijven wel te verzetten; die
  raken geen prijs en houden hun eigen capaciteit- en cutoffcontrole.
  Uitzondering: een met Mollie betaalde cadeauorder (``customer_may_add_to_gift_order``).
  Daar mag de klant de betaalde regels wijzigen; de cadeauregel blijft precies
  staan. Verlagen weigert het Mollie-pad al en een groter verschil loopt via de
  wijzigingsbetaling, dus er komt niets onbetaald bij. Zo hoeft een klant niet
  te bellen om er een brood bij te doen (Wilma, 26 nov 2026).
- De bakkerij mag de betaalde regels bewerken, maar de cadeauregel blijft staan:
  zelfde aantal, EUR 0, niet verwijderen. Annuleren kan altijd.
- Een cadeauorder is geen sjabloon voor een vaste bestelling.
- Het cadeauproduct zelf (``GiftCampaign.product``) is alleen via code of token
  te krijgen. Een klant zet het nergens bij of hoger in een bestaande bestelling,
  en de bakkerij kan het niet per ongeluk gratis toevoegen omdat het geen prijs
  heeft (spec 27). Met een prijs mag de bakkerij het wel los verkopen.

Waarom de klant de regels van een cadeauorder niet zelf wijzigt (en we niet
herprijzen): een EUR 0-cadeauorder heeft geen betaalwijze, dus het klantpad zou
betaalde extra's zonder betaling doorvoeren; het vrijgestelde minimumbedrag en de
wijzigingsbetaling zouden elk een eigen cadeauregel nodig hebben. Annuleren en
opnieuw bestellen (herbestellen neemt geen cadeau mee) dekt de klantwens veilig.

Leest alleen; maakt niets aan. De opgeslagen binding telt, nooit een code in de
request.

Een verzilverde actiecode (``promotions.PromoRedemption``, docs/features/actiecodes.md)
is voor al deze grendels hetzelfde: één gratis regel van EUR 0 met ``PROTECT``-binding.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from django.db.models import Q, Sum
from django.utils.translation import gettext

from gifts.models import GiftCampaign
from gifts.services.quote import GIFT_NO_EXTRA
from orders.services.order_edit import OrderEditNotAllowed

if TYPE_CHECKING:
    from orders.models import Order

GIFT_ORDER_LOCKED = (
    "In deze bestelling zit een cadeau. Daarom kun je de producten niet online "
    "wijzigen. Wil je iets anders? Neem contact op met de bakkerij."
)
GIFT_LINE_LOCKED = (
    "Het cadeau in deze bestelling blijft precies zoals het is. Pas alleen "
    "de andere regels aan, of annuleer de hele bestelling."
)
GIFT_NO_SCHEDULE = "Van een bestelling met een cadeau kan geen vaste bestelling gemaakt worden."
GIFT_PRODUCT_UNPRICED = (
    "Het cadeaubroodje heeft voor deze klant geen prijs en kan daarom niet los "
    "worden toegevoegd. Gratis kan het alleen via een cadeaucode."
)


def order_has_gift(order: Order) -> bool:
    """Of aan deze bestelling een verzilverd cadeau of een actiecode hangt (één query)."""
    from orders.models import Order as OrderModel

    if order.pk is None:
        return False
    return bool(
        OrderModel.objects.filter(tenant_id=order.tenant_id, pk=order.pk)
        .filter(Q(gift_grant__isnull=False) | Q(promo_redemption__isnull=False))
        .exists()
    )


def gift_line_ids(order: Order) -> set[int]:
    """De ID's van de gratis regel(s) van deze bestelling: cadeau en actiecode (één query)."""
    from orders.models import OrderLine

    if order.pk is None:
        return set()
    return set(
        OrderLine.objects.filter(order__tenant_id=order.tenant_id, order_id=order.pk)
        .filter(Q(gift_grant__isnull=False) | Q(promo_redemption__isnull=False))
        .values_list("pk", flat=True)
    )


def customer_may_add_to_gift_order(order: Order) -> bool:
    """Of de klant de betaalde regels van deze cadeauorder zelf mag wijzigen.

    Alleen bij een met Mollie betaalde bestelling: daar is een betaalweg voor
    extra's (contant verschil of wijzigingsbetaling) en weigert het klantpad
    verlagen. Een kortingsorder (actiecode of kassakorting in de regels) blijft
    altijd dicht, net als een cadeauorder zonder betaling.
    """
    from promotions.services.policy import order_has_promo_discount

    if (order.payment_method or "").strip() != "mollie" or order.amount_paid <= 0:
        return False
    return not order_has_promo_discount(order)


def customer_gift_locked(order: Order) -> bool:
    """Of de producten van deze bestelling voor de klant helemaal vastzitten."""
    from promotions.services.policy import order_has_promo_discount

    if order_has_promo_discount(order):
        return True
    return order_has_gift(order) and not customer_may_add_to_gift_order(order)


def ensure_customer_lines_editable(
    order: Order, new_lines: Iterable[tuple[int, int]] | None = None
) -> None:
    """Weiger een regelwijziging door de klant op een cadeau- of kortingsorder.

    Een betaalde cadeauorder (``customer_may_add_to_gift_order``) mag wel, als
    elke cadeauregel met hetzelfde aantal in ``new_lines`` blijft staan. Zonder
    ``new_lines`` (alleen de vraag of er iets mag) blijft een cadeauorder dicht.

    Raises:
        OrderEditNotAllowed: ``GIFT_ORDER_LOCKED`` (dicht) of ``GIFT_LINE_LOCKED``
        (cadeauregel weg of anders).
    """
    from vouchers.services.line_policy import ensure_customer_voucher_lines_kept

    if new_lines is not None:
        new_lines = list(new_lines)  # twee toetsen lezen dezelfde regels
    ensure_customer_voucher_lines_kept(order, new_lines)
    if customer_gift_locked(order):
        raise OrderEditNotAllowed(GIFT_ORDER_LOCKED)
    protected = gift_line_ids(order)
    if not protected:
        return
    if new_lines is None:
        raise OrderEditNotAllowed(GIFT_ORDER_LOCKED)
    requested: dict[int, int] = {}
    for product_id, quantity in new_lines:
        requested[product_id] = requested.get(product_id, 0) + quantity
    for product_id, quantity in order.lines.filter(pk__in=protected).values_list(
        "product_id", "quantity"
    ):
        if requested.get(product_id) != quantity:
            raise OrderEditNotAllowed(GIFT_LINE_LOCKED)


def gift_product_ids(tenant_id: int, product_ids: Iterable[int | None]) -> set[int]:
    """Welke van deze producten een cadeauproduct zijn (elke campagne, één query).

    Ook een gepauzeerde of afgelopen campagne telt: het product blijft een
    cadeauproduct zolang er rechten aan kunnen hangen.
    """
    wanted = {pk for pk in product_ids if pk is not None}
    if not wanted:
        return set()
    return set(
        GiftCampaign.objects.filter(tenant_id=tenant_id, product_id__in=wanted).values_list(
            "product_id", flat=True
        )
    )


def ensure_no_extra_gift_product(order: Order, new_lines: Iterable[tuple[int, int]]) -> None:
    """Weiger dat een klant een cadeauproduct toevoegt of het aantal verhoogt.

    ``new_lines`` volgt het klantpad: ``(product_id, quantity)``. Een stuk dat al
    op de bestelling staat (door de bakkerij aangeslagen) mag blijven of omlaag.

    Raises:
        OrderEditNotAllowed: met klanttekst ``GIFT_NO_EXTRA``.
    """
    requested: dict[int, int] = {}
    for product_id, quantity in new_lines:
        requested[product_id] = requested.get(product_id, 0) + quantity
    gifts = gift_product_ids(order.tenant_id, requested)
    if not gifts:
        return
    current = dict(
        order.lines.filter(product_id__in=gifts)
        .values("product_id")
        .annotate(total=Sum("quantity"))
        .values_list("product_id", "total")
    )
    if any(requested[pk] > (current.get(pk) or 0) for pk in gifts):
        raise OrderEditNotAllowed(gettext(GIFT_NO_EXTRA))


def ensure_customer_lines_allowed(order: Order, new_lines: Iterable[tuple[int, int]]) -> None:
    """Alle cadeauregels voor een regelwijziging door de klant (service-vangnet).

    Raises:
        OrderEditNotAllowed: cadeauorder (``GIFT_ORDER_LOCKED``) of extra
        cadeauproduct (``GIFT_NO_EXTRA``).
    """
    new_lines = list(new_lines)
    ensure_customer_lines_editable(order, new_lines)
    ensure_no_extra_gift_product(order, new_lines)


def ensure_unpriced_product_is_no_gift(order: Order, product_id: int) -> None:
    """Weiger een cadeauproduct zonder prijs, zodat het nooit stil EUR 0 wordt.

    Alleen aanroepen als er geen prijs is gevonden en er geen bewuste prijs is
    opgegeven; ``add_order_line`` zou anders EUR 0 rekenen.

    Raises:
        ValueError: met tekst ``GIFT_PRODUCT_UNPRICED``.
    """
    if gift_product_ids(order.tenant_id, [product_id]):
        raise ValueError(GIFT_PRODUCT_UNPRICED)


def ensure_gift_lines_kept(order: Order, updates: Iterable[dict[str, Any]]) -> None:
    """Weiger een regelvervanging die de cadeauregel weghaalt of verandert.

    ``updates`` volgt ``OrderEditService.update_order_lines``: dicts met
    ``line_id``, ``quantity`` en ``price`` (incl. btw per stuk). De cadeauregel
    moet erin staan met ongewijzigd aantal en prijs EUR 0.

    Raises:
        OrderEditNotAllowed: met tekst ``GIFT_LINE_LOCKED``, of ``VOUCHER_LINE_LOCKED`` als de
        regel een uitgegeven cadeaubon draagt (``vouchers.services.line_policy``).
    """
    from vouchers.services.line_policy import ensure_voucher_lines_kept

    ensure_voucher_lines_kept(order, updates)
    protected = gift_line_ids(order)
    if not protected:
        return
    quantities = dict(order.lines.filter(pk__in=protected).values_list("pk", "quantity"))
    by_id = {update.get("line_id"): update for update in updates}
    for line_id in protected:
        update = by_id.get(line_id)
        if update is None:
            raise OrderEditNotAllowed(GIFT_LINE_LOCKED)
        if _as_int(update.get("quantity")) != quantities.get(line_id):
            raise OrderEditNotAllowed(GIFT_LINE_LOCKED)
        if _as_decimal(update.get("price")) != Decimal("0"):
            raise OrderEditNotAllowed(GIFT_LINE_LOCKED)


def ensure_order_not_gift_template(order: Order) -> None:
    """Weiger een cadeauorder als bron van een vaste bestelling.

    Raises:
        ValueError: met tekst ``GIFT_NO_SCHEDULE``; de aanroeper vertaalt naar
        zijn eigen fouttype.
    """
    if order_has_gift(order):
        raise ValueError(GIFT_NO_SCHEDULE)


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_decimal(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
