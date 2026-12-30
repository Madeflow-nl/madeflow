"""Profiel lezen na sessiebeveiliging; requestcache verleent geen toegangsrechten."""

from __future__ import annotations

from typing import cast

from django.conf import settings
from django.http import HttpRequest

from accounts.services.customer_language import get_language_customer
from core.hostnames import WEBSHOP_URLCONFS
from core.language_policy import resolve_interactive_language
from core.models import TenantStaff

StaffCache = tuple[tuple[int, int, str], TenantStaff | None]


def get_request_staff(request: HttpRequest) -> TenantStaff | None:
    """Eén actuele lookup per actor/tenant/toepassing, ook als de relatie ontbreekt."""
    tenant = getattr(request, "tenant", None)
    user = request.user
    if not user.is_authenticated or not user.is_active or tenant is None:
        return None
    key = (user.pk, tenant.pk, getattr(request, "urlconf", settings.ROOT_URLCONF))
    cached = cast(StaffCache | None, getattr(request, "_language_staff_cache", None))
    if cached is not None and cached[0] == key:
        return cached[1]
    staff = (
        TenantStaff.objects.filter(user=user, tenant=tenant, is_active=True, user__is_active=True)
        .select_related("tenant")
        .first()
    )
    request._language_staff_cache = (key, staff)  # type: ignore[attr-defined]
    return staff


def superuser_language_key(request: HttpRequest) -> str:
    """Apart van gastcookie; een gedeelde sessie mag niet tussen hosts doorwerken."""
    tenant = getattr(request, "tenant", None)
    return (
        f"mf_language:{getattr(tenant, 'pk', None)}:{request.get_host().lower()}:{request.user.pk}"
    )


def profile_language(request: HttpRequest) -> str:
    """Ontbrekende shopbinding blijft gast; een leeg bestaand profiel volgt de tenant."""
    tenant = getattr(request, "tenant", None)
    user = request.user
    guest = request.LANGUAGE_CODE
    if tenant is None or not user.is_authenticated or not user.is_active:
        return guest
    urlconf = getattr(request, "urlconf", settings.ROOT_URLCONF)
    if urlconf in WEBSHOP_URLCONFS:
        customer = get_language_customer(tenant=tenant, user=user)
        return (
            resolve_interactive_language(tenant, customer.language_preference)
            if customer is not None
            else guest
        )
    if urlconf not in {"bakery_backoffice.urls", "kassa.urls"}:
        return guest
    staff = get_request_staff(request)
    if staff is not None:
        return resolve_interactive_language(tenant, staff.language_preference)
    preference = request.session.get(superuser_language_key(request)) if user.is_superuser else None
    return resolve_interactive_language(tenant, preference)
