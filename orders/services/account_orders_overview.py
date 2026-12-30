"""Read-side service voor de account-bestellingen pagina.

Bouwt een ``AccountOrdersOverview`` met:
- splitsing van orders in 'actief' (lopend, datum in toekomst) en 'eerdere';
- per actieve order een ``is_editable`` flag via ``levering_te_wijzigen`` (zelfde
  deadline als Mijn herhalingen: strengste van bakkerij en klant);
- per order een locatie-label ("Afhaalpunt:" / "Bezorgadres:") en value;
- per past order een hele regel met datum ("Afgehaald op 10 mei 2026").

Labels en regels staan in de actieve taal (tekstbatch 51T004); in NL woordelijk gelijk.

Bedoeld om uit ``accounts/views/shop_self_service.py:shop_orders`` aangeroepen
te worden zodat de view klein blijft en de business-regels testbaar zijn in
isolatie.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db.models import Prefetch
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext

from core.constants import ORDER_STATUS_CANCELLED, ORDER_STATUS_FAILED
from orders.services.order_classification import classify_orders, effective_fulfilment_date
from recurring_orders.services.levering import levering_te_wijzigen
from shop.services.klant_status import klant_statuslabel
from shop.services.reorder import build_cart_items_from_order, with_reorder_data
from shop.templatetags.relative_date import relative_label_text

if TYPE_CHECKING:
    from core.models import Tenant
    from customers.models import Customer
    from orders.models import Order


PAST_INITIAL_LIMIT_DEFAULT = 5


@dataclass
class OrderCardData:
    """Per-order presentatiedata voor de bestellingen-template."""

    order: Order
    effective_date: date | None
    relative_label: str
    location_label: str
    location_value: str
    is_editable: bool
    cart_items: list[dict[str, Any]]
    reorder_element_id: str
    reorder_skipped_count: int
    is_past: bool
    # Hele regel voor een eerdere kaart, met datum in de actieve taal; leeg bij lopend.
    past_line: str
    # Statuswoord voor de klant (`shop.services.klant_status`), niet het bakkerswoord.
    status_label: str
    # Komt deze bestelling uit een vaste bestelling (reverse OneToOne `schedule_link`)?
    uit_vaste_bestelling: bool
    # Mag deze bestelling automatisch terugkomen, en zo nee, wat leest de klant?
    # Wordt na het bouwen gevuld door de view, die de poort per fulfilment-vorm
    # één keer bevraagt in plaats van per kaart (`accounts/views/shop_self_service.py`).
    recurring_allowed: bool = False
    recurring_reason: str = ""
    # Recepten (digitale regels) met een knop "Mail opnieuw"; gevuld door de view in één
    # query voor de hele lijst (`orders.services.recept_mail.zet_recepten_op_de_kaarten`).
    recept_regels: list[Any] = field(default_factory=list)


@dataclass
class AccountOrdersOverview:
    """Splitsing actief/eerdere met telling voor template-rendering."""

    active: list[OrderCardData] = field(default_factory=list)
    past: list[OrderCardData] = field(default_factory=list)
    past_total_count: int = 0
    past_initial_limit: int = PAST_INITIAL_LIMIT_DEFAULT


def _format_delivery_address(order: Order) -> str:
    """Compose 'address_1, postcode city' uit ``get_effective_shipping_address``."""
    addr = order.get_effective_shipping_address()
    address_1 = (addr.get("address_1") or "").strip()
    postcode = (addr.get("postcode") or "").strip()
    city = (addr.get("city") or "").strip()
    parts: list[str] = []
    if address_1:
        parts.append(address_1)
    tail = " ".join(p for p in [postcode, city] if p)
    if tail:
        parts.append(tail)
    return ", ".join(parts)


def _resolve_location(order: Order, customer: Customer) -> tuple[str, str]:
    """Bepaal (location_label, location_value) op basis van fulfilment-type.

    Pickup: 'Afhaalpunt:' + pickup_location.name (alleen naam, geen adres).
    Delivery: 'Bezorgadres:' + samengesteld adres. Bij wholesale (is_business)
    wordt company_name vooraan toegevoegd zodat de afnemer-naam zichtbaar is.
    """
    if order.fulfilment_type == "pickup":
        name = order.pickup_location.name if order.pickup_location else gettext("(onbekend)")
        return (gettext("Afhaalpunt:"), name)
    if order.is_digital:
        return (gettext("Recepten:"), gettext("per mail"))

    adres = _format_delivery_address(order)
    if customer.is_business and customer.company_name:
        if adres:
            value = f"{customer.company_name} - {adres}"
        else:
            value = customer.company_name
    else:
        value = adres or gettext("(onbekend)")
    return (gettext("Bezorgadres:"), value)


def _resolve_past_line(order: Order, eff_date: date | None) -> str:
    """Regel voor verleden-cards: "Afgehaald op 10 mei 2026" in de actieve taal.

    Status cancelled/failed wint (klant zag de order nooit gefulfilled).
    Anders: pickup-leidend werkwoord op basis van welke datum gevuld was. Zonder
    passende datum een lege regel.
    """
    datum = date_format(eff_date, "j F Y") if eff_date else ""
    if order.status in {ORDER_STATUS_CANCELLED, ORDER_STATUS_FAILED}:
        return gettext("Geannuleerd op %(datum)s") % {"datum": datum}
    if order.is_digital:
        return gettext("Besteld op %(datum)s") % {"datum": datum}
    if order.pickup_date is not None:
        return gettext("Afgehaald op %(datum)s") % {"datum": datum}
    if order.delivery_date is not None:
        return gettext("Bezorgd op %(datum)s") % {"datum": datum}
    return ""


def _uit_vaste_bestelling(order: Order) -> bool:
    """Hangt er een `ScheduleOrderLink` aan deze bestelling? Geen query met select_related."""
    from recurring_orders.models import ScheduleOrderLink

    try:
        return order.schedule_link is not None
    except ScheduleOrderLink.DoesNotExist:
        return False


def _build_card_data(
    order: Order,
    customer: Customer,
    today: date,
    now: Any,
    price_lookup: dict[int, Decimal],
    is_past: bool,
) -> OrderCardData:
    eff_date = effective_fulfilment_date(order)
    location_label, location_value = _resolve_location(order, customer)
    from accounts.utils import account_for_customer

    # Account in het geheugen van het klantobject: één query voor de hele lijst.
    cart_items, skipped = build_cart_items_from_order(
        order,
        price_lookup=price_lookup,
        account=account_for_customer(customer),
        lines=order.lines.all(),  # voorgeladen in build_for_customer
    )

    if is_past:
        relative_label = ""
        is_editable = False
        past_line = _resolve_past_line(order, eff_date)
    else:
        relative_label = relative_label_text(eff_date, today)
        is_editable = levering_te_wijzigen(order, now)
        past_line = ""

    return OrderCardData(
        order=order,
        effective_date=eff_date,
        relative_label=relative_label,
        location_label=location_label,
        location_value=location_value,
        is_editable=is_editable,
        cart_items=cart_items,
        reorder_element_id=f"reorder-items-data-{order.id}",
        reorder_skipped_count=skipped,
        is_past=is_past,
        past_line=past_line,
        status_label=klant_statuslabel(order, now),
        uit_vaste_bestelling=_uit_vaste_bestelling(order),
    )


def build_for_customer(
    customer: Customer,
    tenant: Tenant,
    today: date,
    price_lookup: dict[int, Decimal],
) -> AccountOrdersOverview:
    """Bouw de overzicht-data voor een klant.

    Doet 1 queryset met ``select_related('pickup_location')`` en 1 voor alle regels. Classificatie
    en sortering gebeurt in-memory via ``orders.services.order_classification``.
    Per actieve order wordt ``levering_te_wijzigen`` aangeroepen (kan extra
    queries doen). Past-orders krijgen ``is_editable=False`` zonder can_edit-call.
    """
    from orders.models import Order, OrderLine

    orders_qs = (
        Order.objects.filter(customer=customer, tenant=tenant)
        # schedule_link mee in dezelfde query: de kaart vraagt het per bestelling.
        .select_related("pickup_location", "schedule_link")
        .prefetch_related(
            # tenant-unscoped: prefetch volgt de tenant-gefilterde orders
            Prefetch("lines", queryset=with_reorder_data(OrderLine.objects.all(), tenant.pk))
        )
        .order_by("-order_date")
    )
    orders_list = list(orders_qs)
    for order in orders_list:
        order.customer = customer  # al geladen, met prijscategorie: geen query per bestelling
    active_orders, past_orders = classify_orders(orders_list, today)

    now = timezone.localtime()

    active_cards = [
        _build_card_data(o, customer, today, now, price_lookup, is_past=False)
        for o in active_orders
    ]
    past_cards = [
        _build_card_data(o, customer, today, now, price_lookup, is_past=True) for o in past_orders
    ]

    return AccountOrdersOverview(
        active=active_cards,
        past=past_cards,
        past_total_count=len(past_cards),
        past_initial_limit=PAST_INITIAL_LIMIT_DEFAULT,
    )
