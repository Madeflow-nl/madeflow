"""Rijpresentatie voor de bestellijst, uitsluitend op vooraf geladen orderdata."""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext_lazy

from core.constants import STATUS_BADGE_CLASSES
from kassa.services.betaalde_delen import betaalde_delen
from orders.services.slot_display import SlotLookup, format_pickup_time_window
from payments.methode_naam import online_betaalnaam
from recurring_orders.services.schedule_state import schedule_run_label

if TYPE_CHECKING:
    from orders.models import Order

_STATUS_BADGE = {key: value.replace("badge--", "") for key, value in STATUS_BADGE_CLASSES.items()}
_STATUS_SHORT_LABELS = {
    "ready_pickup": gettext_lazy("Klaar afhaal"),
    "ready_shipping": gettext_lazy("Klaar verzending"),
}
_FREQUENCY_LABELS = {
    "weekly": gettext_lazy("Wekelijks"),
    "biweekly": gettext_lazy("Tweewekelijks"),
    "monthly": gettext_lazy("Maandelijks"),
    "specific_weekdays": gettext_lazy("Specifieke weekdagen"),
    "custom_interval": gettext_lazy("Eigen interval"),
}


def _payment_fields(order: Order) -> dict[str, Any]:
    paid = order.is_paid
    if paid:
        badge, label, outstanding = "success", "Betaald", ""
    elif (order.payment_method or "") == "on_account":
        badge, label, outstanding = "neutral", "Op rekening", ""
    else:
        badge, label = "warning", "Nog te betalen"
        outstanding = f"{order.total_incl_vat:.2f}".replace(".", ",")
    return {
        "payment_paid": paid,
        "payment_badge": badge,
        "payment_label": label,
        "payment_outstanding": outstanding,
    }


def _korting_fields(order: Order) -> dict[str, Any]:
    """Korting op de order (actiecode of kassa), uit de vooraf geladen regels, geen query.

    ``heeft_korting``: de kassa toont dan geen korting-knoppen meer op Afhalen;
    ``korting_bedrag``: de "waarvan korting"-regel in Geschiedenis (PLAN_KASSA_ACTIECODES).
    """
    bedrag = sum((line.promo_discount or Decimal("0") for line in order.lines.all()), Decimal("0"))
    return {"heeft_korting": bedrag > 0, "korting_bedrag": f"{bedrag:.2f}"}


def _recurring_fields(order: Order) -> dict[str, Any]:
    link = getattr(order, "schedule_link", None)
    if link is None or link.schedule_id is None:
        return {"is_recurring": False, "recurring_label": ""}
    schedule = link.schedule
    label = _FREQUENCY_LABELS.get(schedule.frequency, schedule.frequency)
    return {"is_recurring": True, "recurring_label": schedule_run_label(schedule, label)}


def build_order_list_item(
    order: Order,
    *,
    customer_label: str,
    lines: list[dict[str, Any]],
    slot_lookup: SlotLookup,
    slots_enabled: bool,
    split_position: tuple[int | None, int | None],
    shipping: dict[str, Any] | None,
    custom_text_summary: str,
    has_custom_text: bool,
) -> dict[str, Any]:
    """Behoud het JSON-contract; relaties en herhaalcache zijn vooraf geladen.

    Bewust >40 regels: de vlakke veldmapping houdt het bestaande publieke
    contract bij elkaar. Betaal- en herhaalkeuzes hebben eigen kleine helpers.
    Geen writes: de view markeert pas na serialisatie de getoonde orders gezien.
    """
    # audit: geen gebruikersactie - zuivere presentatie van geladen orderdata
    relevant_date = order.fulfilment_date
    location = order.pickup_location
    return {
        "id": order.pk,
        "order_number": order.order_number or "",
        "customer_name": customer_label,
        "status": order.status,
        "status_display": order.display_status,
        "status_display_short": str(_STATUS_SHORT_LABELS.get(order.status, order.display_status)),
        "status_badge": _STATUS_BADGE.get(order.status, "neutral"),
        **_payment_fields(order),
        # Kassa-Mollie: de echte methode volgens Mollie voor Geschiedenis; leeg = niet van toepassing.
        "online_betaalwijze": (
            online_betaalnaam(order)
            if order.payment_method == "mollie" and order.created_via == "kassa"
            else ""
        ),
        "price_category_slug": (
            order.customer.price_category.slug
            if order.customer and order.customer.price_category_id
            else "retail"
        ),
        "is_on_account": (order.payment_method or "") == "on_account",
        "is_invoiced": order.invoice_id is not None,
        # Historische pickup_date-keys blijven ook bij bezorging/digitaal bestaan.
        "pickup_date": relevant_date.isoformat() if relevant_date else "",
        "pickup_date_display": date_format(relevant_date, "D d M") if relevant_date else "",
        "pickup_date_short": date_format(relevant_date, "D j") if relevant_date else "",
        "pickup_time": format_pickup_time_window(order, slot_lookup) if slots_enabled else "",
        "pickup_location_name": location.name if location else "",
        "location_display": order.location_display,
        "total": f"{order.total_incl_vat:.2f}",
        # Snapshotbedragen, met vooraf geladen betalingen en refunds, niet herprijzen.
        "openstaand_saldo": f"{order.outstanding_balance:.2f}",
        "terug_saldo": f"{order.refund_due:.2f}",
        # Wat er al betaald is, per betaling: de groene stroken bij splitsen aan de kassa.
        "betalingen": betaalde_delen(order),
        **_korting_fields(order),
        "has_notes": bool(order.notes),
        "notes": (order.notes or "")[:200],
        "is_seen": order.is_seen,
        "fulfilment_type": order.fulfilment_type or "pickup",
        "is_post": bool(order.shipping_method),
        "ingepakt": order.ingepakt_op is not None,
        "verzend": shipping,
        "is_split_parent": order.is_split_parent,
        "split_parent_id": order.split_parent_id,
        "split_index": split_position[0],
        "split_total": split_position[1],
        "can_select": bool(relevant_date and order.customer_id and not order.is_split_parent),
        **_recurring_fields(order),
        "has_custom_text": has_custom_text,
        "custom_text_summary": custom_text_summary,
        "lines": lines,
        "created_via": order.created_via,
        "payment_method": order.payment_method or "",
        "order_date_iso": (
            timezone.localtime(order.order_date).date().isoformat() if order.order_date else ""
        ),
        "order_time": (
            date_format(timezone.localtime(order.order_date), "H:i") if order.order_date else ""
        ),
    }
