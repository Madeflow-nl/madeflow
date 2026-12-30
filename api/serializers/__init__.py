# Public symbols imported by external consumers (api/urls.py, api/views.py,
# core/tests_tenant_audit.py, products/tests/__init__.py, api/tests*) — niet
# wijzigen zonder consumer-check. Per ADR-0002: serializers per resource in
# eigen submodule, dit __init__.py houdt het publieke oppervlak stabiel zodat
# externe imports niet hoeven te breken bij interne herindeling.

from __future__ import annotations

from .product_mgmt import (
    CapacityBreakdownQuerySerializer,
    CapacityBreakdownSerializer,
    CapacityOverrideSerializer,
    ProductChangeLogSerializer,
    ProductManagementSerializer,
    ProductOptionSerializer,
    ProductPriceManagementSerializer,
    VariantSummarySerializer,
)
from .webshop_catalog import (
    PickupLocationSerializer,
    ProductCategorySerializer,
    ProductSerializer,
    WebshopOptionSerializer,
    WebshopVariantSerializer,
)
from .webshop_js_errors import JsErrorSerializer
from .webshop_order import (
    OrderCreateSerializer,
    OrderLineInputSerializer,
    OrderLineStatusSerializer,
    OrderStatusSerializer,
)
from .webshop_verzendquote import VerzendquoteRegelSerializer, VerzendquoteSerializer

__all__ = [
    "CapacityBreakdownQuerySerializer",
    "CapacityBreakdownSerializer",
    "CapacityOverrideSerializer",
    "JsErrorSerializer",
    "OrderCreateSerializer",
    "OrderLineInputSerializer",
    "OrderLineStatusSerializer",
    "OrderStatusSerializer",
    "PickupLocationSerializer",
    "ProductCategorySerializer",
    "ProductChangeLogSerializer",
    "ProductManagementSerializer",
    "ProductOptionSerializer",
    "ProductPriceManagementSerializer",
    "ProductSerializer",
    "VariantSummarySerializer",
    "VerzendquoteRegelSerializer",
    "VerzendquoteSerializer",
    "WebshopOptionSerializer",
    "WebshopVariantSerializer",
]
