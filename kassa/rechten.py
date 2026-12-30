"""Rechten in de kassa per medewerker (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT, de productowner 30 nov 2026).

Drie rechten: derving invoeren (dagafsluiten), de la tellen (kassatelling) en het dagrapport
bekijken. Ze gelden voor de rol kassamedewerker en staan standaard uit; een medewerker, bakker
of eigenaar mag het altijd (die rollen kunnen het al in de backoffice). Superuser en een
demo-zaak volgen dezelfde vrijstelling als ``core.mixins.role_required``.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import TYPE_CHECKING, Any

from django.core.exceptions import PermissionDenied
from django.utils.translation import gettext as _

from core.language_profiles import get_request_staff
from core.models import TenantStaff

if TYPE_CHECKING:
    from django.http import HttpRequest, HttpResponse

RECHTEN = ("derving", "kastelling", "dagrapport")


def mag(staff: TenantStaff | None, recht: str) -> bool:
    """Mag deze medewerker dit in de kassa? Alleen een kassamedewerker heeft een schakelaar."""
    if recht not in RECHTEN:
        raise ValueError(recht)
    if staff is None or not staff.is_active:
        return False
    if staff.role != TenantStaff.ROLE_CASHIER:
        return True
    return bool(getattr(staff, f"mag_{recht}"))


def mag_request(request: HttpRequest, recht: str) -> bool:
    """``mag`` voor wie dit verzoek doet, met de vrijstellingen van ``role_required``."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    tenant = getattr(request, "tenant", None)
    if tenant is not None and tenant.is_demo:
        return True
    staff = getattr(request, "staff", None) or get_request_staff(request)
    return mag(staff, recht)


def recht_vereist(
    recht: str,
) -> Callable[[Callable[..., HttpResponse]], Callable[..., HttpResponse]]:
    """Decorator na ``role_required``: zonder dit recht "geen toegang", ook via het adres."""

    def decorator(view_func: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
        @wraps(view_func)
        def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
            if not mag_request(request, recht):
                raise PermissionDenied(_("Je hebt geen toegang tot deze pagina."))
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator
