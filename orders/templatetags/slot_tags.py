"""Template-tags voor de afhaal-tijdslot-weergave (backoffice lees-kant).

Dunne wrapper rond ``orders.services.slot_display`` zodat server-rendered
templates (quickview, orderdetail) het tijdslot tonen zonder logica in de template.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django import template

from orders.services.slot_display import SlotLookup, format_pickup_time_window

if TYPE_CHECKING:
    from orders.models import Order

register = template.Library()


@register.simple_tag
def pickup_window(order: Order, slot_lookup: SlotLookup) -> str:
    """Geef "09:00–11:00" voor een order met tijdslot, of "" (geen weergave)."""
    return format_pickup_time_window(order, slot_lookup)
