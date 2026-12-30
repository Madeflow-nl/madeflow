from __future__ import annotations

from typing import Literal

Channel = Literal[
    "website_banner",
    "order_confirmation",
    "order_modified",
    "ready_for_pickup",
    "invoice",
]

CHANNEL_WEBSITE_BANNER: Channel = "website_banner"
CHANNEL_ORDER_CONFIRMATION: Channel = "order_confirmation"
CHANNEL_ORDER_MODIFIED: Channel = "order_modified"
CHANNEL_READY_FOR_PICKUP: Channel = "ready_for_pickup"
CHANNEL_INVOICE: Channel = "invoice"

ALL_CHANNELS: list[Channel] = [
    CHANNEL_WEBSITE_BANNER,
    CHANNEL_ORDER_CONFIRMATION,
    CHANNEL_ORDER_MODIFIED,
    CHANNEL_READY_FOR_PICKUP,
    CHANNEL_INVOICE,
]

CHANNEL_TO_FIELD: dict[Channel, str] = {
    CHANNEL_WEBSITE_BANNER: "show_on_website",
    CHANNEL_ORDER_CONFIRMATION: "show_in_order_confirmation",
    CHANNEL_ORDER_MODIFIED: "show_in_order_modified",
    CHANNEL_READY_FOR_PICKUP: "show_in_ready_for_pickup",
    CHANNEL_INVOICE: "show_in_invoice",
}
