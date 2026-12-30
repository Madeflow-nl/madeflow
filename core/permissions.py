"""DRF permissions for tenant-aware role checks."""

from __future__ import annotations

from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.views import APIView


class RolePermission(BasePermission):  # type: ignore[misc]
    """DRF permission dat TenantStaff rolniveau controleert.

    Gebruik op een DRF APIView of ViewSet::

        class MyViewSet(ModelViewSet):
            permission_classes = [IsAuthenticated, RolePermission]
            required_role = TenantStaff.ROLE_BAKER
    """

    def has_permission(self, request: Request, view: APIView) -> bool:
        if not request.user.is_authenticated:
            return False
        if request.user.is_superuser:
            return True

        tenant = getattr(request, "tenant", None)
        if not tenant:
            return False

        # Demo tenants: bypass role check
        if tenant.is_demo:
            return True

        from core.models import TenantStaff

        required_role = getattr(view, "required_role", TenantStaff.ROLE_OWNER)
        staff = TenantStaff.objects.filter(
            user=request.user,
            tenant=tenant,
            is_active=True,
        ).first()

        if not staff:
            return False

        return bool(staff.has_role(required_role))
