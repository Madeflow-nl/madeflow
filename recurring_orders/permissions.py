"""DRF permissions voor recurring-orders API (COMMIT_20)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rest_framework.permissions import BasePermission

from accounts.utils import get_customer_account
from recurring_orders.services.access import medewerker_in_tenant

if TYPE_CHECKING:
    from rest_framework.request import Request
    from rest_framework.views import APIView

    from recurring_orders.models import OrderSchedule


class OwnsScheduleOrTenantStaff(BasePermission):  # type: ignore[misc]
    """Schedule mag gemuteerd worden door:

    - actieve medewerker vanaf employee van de schedule.tenant (of superuser);
    - de CustomerAccount-eigenaar van schedule.customer in dezelfde tenant.
    """

    def has_object_permission(self, request: Request, view: APIView, obj: OrderSchedule) -> bool:
        user = request.user
        if not user.is_authenticated:
            return False
        tenant = getattr(request, "tenant", None)
        if tenant is None or obj.tenant_id != tenant.id:
            return False
        if is_medewerker(request):
            return True
        account = get_customer_account(request)
        if account is None or account.tenant_id != tenant.id:
            return False
        return bool(obj.customer_id == account.customer_id)


def is_medewerker(request: Request) -> bool:
    """Superuser of actieve medewerker vanaf employee in deze bakkerij (kassa niet).

    Zelfde drempel als de Herhalingen-pagina (`role_required(ROLE_EMPLOYEE)`),
    inclusief de demo-bypass daar, maar alleen voor wie staff is: een klant op een
    demo-bakkerij wordt hier geen medewerker.
    """
    return medewerker_in_tenant(request.user, getattr(request, "tenant", None))


class HerhalingToegang(BasePermission):  # type: ignore[misc]
    """Alle API-acties: medewerker vanaf employee of actieve klant van deze tenant."""

    def has_permission(self, request: Request, view: APIView) -> bool:
        if not request.user.is_authenticated:
            return False
        if is_medewerker(request):
            return True
        tenant = getattr(request, "tenant", None)
        account = get_customer_account(request)
        return bool(
            tenant is not None
            and account is not None
            and account.is_active
            and account.tenant_id == tenant.pk
            and account.customer.tenant_id == tenant.pk
        )


class EigenaarOfMedewerker(BasePermission):  # type: ignore[misc]
    """Vaste bestelling wijzigen: de klant op zijn eigen afspraak, of een medewerker vanaf employee.

    Beslissing 1a (checkplan 2 okt 2026): kassa (cashier) mag niet, ook niet via de API.
    """

    def has_object_permission(self, request: Request, view: APIView, obj: OrderSchedule) -> bool:
        tenant = getattr(request, "tenant", None)
        if not request.user.is_authenticated or tenant is None or obj.tenant_id != tenant.id:
            return False
        if is_medewerker(request):
            return True
        account = get_customer_account(request)
        if account is None or account.tenant_id != tenant.id:
            return False
        return bool(obj.customer_id == account.customer_id)
