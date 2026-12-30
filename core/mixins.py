"""View mixins and decorators for tenant-aware views."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from functools import wraps
from typing import Any

from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseBase
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views import View

from core.language_profiles import get_request_staff


class BackofficeLoginRequiredMixin(LoginRequiredMixin):
    """LoginRequiredMixin met tenant-toegangscontrole.

    Volgorde:
    1. Ingelogd? (LoginRequiredMixin)
    2. Superuser? -> alles toegestaan
    3. Actief TenantStaff record voor request.tenant? -> toegestaan
    4. Anders -> 403

    Zet request.staff op het TenantStaff record.
    Updatet last_active_at max eens per uur.
    """

    login_url: str = "/login/"

    def dispatch(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
        # Auth check (repliceert LoginRequiredMixin)
        if not request.user.is_authenticated:
            return self.handle_no_permission()

        # Superusers bypassen tenant check
        if request.user.is_superuser:
            request.staff = None  # type: ignore[attr-defined]
            return super().dispatch(request, *args, **kwargs)

        # Tenant check
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            raise Http404("Tenant not found")

        # Demo tenants: bypass role check.
        # DemoReadOnlyMiddleware blokkeert schrijven, op de proefroutes uit core/demo_schrijven.py na.
        if tenant.is_demo:
            request.staff = None  # type: ignore[attr-defined]
            return super().dispatch(request, *args, **kwargs)

        from core.models import TenantStaff

        staff = get_request_staff(request)

        if staff is None:
            # Geen render hier: raise PermissionDenied zodat de actieve urlconf
            # zijn eigen handler403 kiest (backoffice vs kassa-subdomein).
            raise PermissionDenied(_("Je hebt geen toegang tot deze bakkerij."))

        request.staff = staff  # type: ignore[attr-defined]

        # Update last_active_at (max eens per uur)
        now = timezone.now()
        if staff.last_active_at is None or (now - staff.last_active_at) > timedelta(hours=1):
            # tenant-unscoped: pk uit reeds user+tenant-gefilterde staff-rij
            TenantStaff.objects.filter(pk=staff.pk).update(last_active_at=now)

        return super().dispatch(request, *args, **kwargs)


class RoleRequiredMixin:
    """CBV mixin dat een minimale rol vereist.

    Gebruik na BackofficeLoginRequiredMixin in de MRO:

        class MyView(BackofficeLoginRequiredMixin, RoleRequiredMixin, View):
            required_role = TenantStaff.ROLE_BAKER

    Default required_role is ROLE_OWNER (veiligste fallback).
    Superusers bypassen de check.
    """

    required_role: str = "owner"

    def dispatch(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
        # Superusers bypassen
        if request.user.is_superuser:
            return super().dispatch(request, *args, **kwargs)  # type: ignore[misc, no-any-return]

        # Demo tenants: bypass role check
        tenant = getattr(request, "tenant", None)
        if tenant and tenant.is_demo:
            return super().dispatch(request, *args, **kwargs)  # type: ignore[misc, no-any-return]

        staff = getattr(request, "staff", None)
        if staff is None or not staff.has_role(self.required_role):
            raise PermissionDenied(_("Je hebt geen toegang tot deze pagina."))

        return super().dispatch(request, *args, **kwargs)  # type: ignore[misc, no-any-return]


def role_required(
    minimum_role: str,
) -> Callable[[Callable[..., HttpResponse]], Callable[..., HttpResponse]]:
    """FBV decorator dat een minimale rol vereist.

    Gebruik:
        @login_required(login_url="/login/")
        @role_required("baker")
        def my_view(request):
            ...
    """

    def decorator(view_func: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
        @wraps(view_func)
        def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
            if request.user.is_superuser:
                return view_func(request, *args, **kwargs)

            # Demo tenants: bypass role check
            tenant = getattr(request, "tenant", None)
            if tenant and tenant.is_demo:
                return view_func(request, *args, **kwargs)

            staff = getattr(request, "staff", None)
            # FBVs die @login_required gebruiken i.p.v. BackofficeLoginRequiredMixin
            # hebben geen request.staff — doe zelf de lookup.
            if staff is None and request.user.is_authenticated:
                tenant = getattr(request, "tenant", None)
                if tenant:
                    staff = get_request_staff(request)
                    request.staff = staff  # type: ignore[attr-defined]

            if staff is None or not staff.has_role(minimum_role):
                raise PermissionDenied(_("Je hebt geen toegang tot deze pagina."))

            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator


def has_minimum_role(request: HttpRequest, minimum_role: str) -> bool:
    """Of de huidige gebruiker minstens ``minimum_role`` heeft.

    Spiegelt de bypass-logica van :func:`role_required` (superuser en
    demo-tenant => altijd toegestaan) zodat template-gating exact dezelfde
    permissie volgt als de view-decorator. Bedoeld om view-context booleans
    te zetten (bv. ``can_handle_orders``) i.p.v. op ``is_staff`` te leunen.
    """
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    tenant = getattr(request, "tenant", None)
    if tenant is not None and getattr(tenant, "is_demo", False):
        return True
    staff = getattr(request, "staff", None)
    if staff is None and tenant is not None:
        staff = get_request_staff(request)
    return staff is not None and staff.has_role(minimum_role)


class TenantRequiredMixin(View):
    """CBV mixin that returns 404 when ``request.tenant`` is ``None``."""

    def dispatch(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
        if getattr(request, "tenant", None) is None:
            raise Http404("Tenant not found")
        return super().dispatch(request, *args, **kwargs)


def tenant_required(view_func: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    """FBV decorator that returns 404 when ``request.tenant`` is ``None``."""

    @wraps(view_func)
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        if getattr(request, "tenant", None) is None:
            raise Http404("Tenant not found")
        return view_func(request, *args, **kwargs)

    return wrapper


def schakelaar_vereist(
    veld: str,
) -> Callable[[Callable[..., HttpResponse]], Callable[..., HttpResponse]]:
    """FBV decorator: de pagina bestaat alleen als de schakelaar op de bakkerij aan staat.

    Uit geeft 404, voor elke rol en ook voor een demo-bakkerij. Zet hem onder
    ``@role_required``, zodat een bezoeker zonder toegang niet kan zien wat aan staat.
    """

    def decorator(view_func: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
        @wraps(view_func)
        def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
            tenant = getattr(request, "tenant", None)
            if tenant is None or not getattr(tenant, veld, False):
                raise Http404
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator
