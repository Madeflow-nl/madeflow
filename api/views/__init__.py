# Public symbols imported by api/urls.py — niet wijzigen zonder URL-conf check.
# Per ADR-0002: views per resource in eigen submodule. Dit __init__.py houdt
# het URL-conf-oppervlak stabiel zodat api/urls.py niet hoeft te weten waar
# elke view fysiek leeft. Externe consumers die een view-helper nodig hebben
# importeren rechtstreeks uit de cluster-submodule (bv. api.views.webshop_order)
# zodat private helpers (_underscore_prefixed) niet worden geëleveerd tot
# publieke API.

from __future__ import annotations

from .analytics import analytics_view_noop
from .demo import demo_send_email
from .health import health
from .product_mgmt import (
    ProductPriceToggleView,
    ProductViewSet,
    ProductWebshopToggleView,
)
from .product_options import ProductOptionViewSet
from .webshop_catalog import (
    CategoryListView,
    PickupLocationListView,
    ProductListView,
)
from .webshop_dates import available_dates, checkout_config
from .webshop_herroeping import herroepen_bevestigen_view, herroepen_opzoeken_view
from .webshop_js_errors import js_error_log_view
from .webshop_open_order import open_order_aanpassen_view, open_order_view
from .webshop_order import create_order_view
from .webshop_postcode import postcode_view
from .webshop_promo_quote import promo_quote_view
from .webshop_retour import retour_aanmelden_view, retour_betalen_view
from .webshop_slots import slot_availability_view, slot_hold_view
from .webshop_status import (
    order_status_view,
    rate_product_view,
    submit_review_feedback_view,
)
from .webshop_verzendquote import verzendquote_view

__all__ = [
    "CategoryListView",
    "PickupLocationListView",
    "ProductListView",
    "ProductOptionViewSet",
    "ProductPriceToggleView",
    "ProductViewSet",
    "ProductWebshopToggleView",
    "analytics_view_noop",
    "available_dates",
    "checkout_config",
    "create_order_view",
    "retour_aanmelden_view",
    "retour_betalen_view",
    "verzendquote_view",
    "promo_quote_view",
    "open_order_view",
    "open_order_aanpassen_view",
    "postcode_view",
    "demo_send_email",
    "health",
    "herroepen_bevestigen_view",
    "herroepen_opzoeken_view",
    "js_error_log_view",
    "order_status_view",
    "rate_product_view",
    "slot_availability_view",
    "slot_hold_view",
    "submit_review_feedback_view",
]
