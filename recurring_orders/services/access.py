"""Gedeelde rolgrens voor HTTP en rechtstreekse herhalingsservices."""

from django.contrib.auth.models import AnonymousUser, User
from django.utils.translation import gettext_noop

from core.models import Tenant, TenantStaff

REASON_PAYMENT_STAFF_ONLY = gettext_noop(
    "De betaalwijze van een vaste bestelling wordt door de bakkerij ingesteld."
)


def medewerker_in_tenant(user: User | AnonymousUser | None, tenant: Tenant | None) -> bool:
    """Actieve employee of hoger, met het bestaande superuser/demo-contract."""
    if user is None or not user.is_authenticated or not user.is_active or tenant is None:
        return False
    if user.is_superuser:
        return True
    staff = TenantStaff.objects.filter(user=user, tenant=tenant, is_active=True).first()
    return bool(staff and (tenant.is_demo or staff.has_role(TenantStaff.ROLE_EMPLOYEE)))
