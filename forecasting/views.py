"""Read-only forecast-API: tenant-gescoopt en achter de feature-flag.

Bakker-interne planningsdata, dus `IsAuthenticated` + `RolePermission` (de ingelogde
user moet actieve TenantStaff van de host-tenant zijn, minimaal bakker) + de
feature-flag. Geen schrijf-endpoints; de queryset is altijd op `request.tenant` gescoopt.
"""

from __future__ import annotations

from typing import Any

from rest_framework.exceptions import ValidationError
from rest_framework.generics import ListAPIView
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.request import Request
from rest_framework.views import APIView

from core.models import TenantStaff
from core.permissions import RolePermission
from forecasting.forms import ForecastQueryForm
from forecasting.models import DailyForecast
from forecasting.serializers import DailyForecastSerializer


class ForecastingEnabledPermission(BasePermission):  # type: ignore[misc]
    """Fail-closed: geen `forecasting_enabled` op de tenant = geen toegang."""

    def has_permission(self, request: Request, view: APIView) -> bool:
        tenant = getattr(request, "tenant", None)
        return bool(tenant and tenant.forecasting_enabled)


class DailyForecastListView(ListAPIView):  # type: ignore[misc]
    serializer_class = DailyForecastSerializer
    permission_classes = [IsAuthenticated, RolePermission, ForecastingEnabledPermission]
    required_role = TenantStaff.ROLE_BAKER

    def get_queryset(self) -> Any:
        form = ForecastQueryForm(self.request.GET)
        if not form.is_valid():
            raise ValidationError(form.errors)
        qs = DailyForecast.objects.for_tenant(self.request.tenant)
        van = form.cleaned_data.get("date_from")
        tot = form.cleaned_data.get("date_to")
        if van:
            qs = qs.filter(date__gte=van)
        if tot:
            qs = qs.filter(date__lte=tot)
        return qs.order_by("date", "segment")
