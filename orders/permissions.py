"""DRF permissions voor order-edit API (COMMIT_15)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rest_framework.permissions import BasePermission

if TYPE_CHECKING:
    from rest_framework.request import Request
    from rest_framework.views import APIView

    from orders.models import Order


class IsOrderOwner(BasePermission):  # type: ignore[misc]
    """Klant mag alleen orders muteren die op zijn/haar eigen CustomerAccount staan.

    Tenant-staff acties lopen via backoffice, niet via deze shop-API.
    `allows_on_account` is een B2B-betaalmethode-flag en geen edit-permissie;
    self-service-edit vereist alleen een eigen account binnen de tenant
    (zelfde gate als de editpagina in shop.views.order_edit).
    """

    def has_object_permission(self, request: Request, view: APIView, obj: Order) -> bool:
        user = request.user
        if not user.is_authenticated:
            return False
        account = getattr(user, "customeraccount", None)
        if account is None or not account.is_active:
            return False
        tenant = getattr(request, "tenant", None)
        if tenant is None or account.tenant_id != tenant.id:
            return False
        return bool(obj.customer_id == account.customer_id and obj.tenant_id == tenant.id)
