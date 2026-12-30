"""URL-routing voor recurring_orders DRF endpoints.

Inkluderen op top-level in bakery_backoffice/urls.py:
    path("api/order-schedules/", include("recurring_orders.urls"))
"""

from __future__ import annotations

from rest_framework.routers import DefaultRouter

from recurring_orders.views import OrderScheduleViewSet

app_name = "recurring_orders"

router = DefaultRouter()
router.register(r"", OrderScheduleViewSet, basename="order-schedules")

urlpatterns = router.urls
