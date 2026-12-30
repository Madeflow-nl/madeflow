"""
Middleware for write lock, tenant-based URL routing, demo read-only mode, and CSP.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from django.conf import settings
from django.contrib import messages
from django.http import HttpRequest, HttpResponse, HttpResponseNotFound, JsonResponse
from django.shortcuts import redirect

from core.hostnames import tenant_routes, unique_domain_map
from core.services.maintenance import is_write_locked


def _is_demo_domain(host: str) -> bool:
    """Check if host is a demo tenant domain."""
    demo_domains: list[str] = getattr(settings, "DEMO_TENANT_DOMAINS", [])
    return host in demo_domains


class TenantRoutingMiddleware:
    """
    Route requests to shop or backoffice URL config based on Host header.

    Builds a domain lookup dict from all tenants with a configured domain:
      - shop domain   → shop.urls
      - backoffice.{domain} → bakery_backoffice.urls

    Unknown domains return 404 when at least one tenant has a domain configured.
    When no domains are configured (dev/test), falls through to ROOT_URLCONF.
    """

    CACHE_TTL = 300  # seconds
    _instance: TenantRoutingMiddleware | None = None

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response
        self._domain_map: dict[str, tuple[int, str]] | None = None
        self._has_custom_domains: bool = False
        self._cache_timestamp: float | None = None
        TenantRoutingMiddleware._instance = self

    @classmethod
    def invalidate_cache(cls) -> None:
        """Force domain map rebuild on next request."""
        if cls._instance:
            cls._instance._domain_map = None
            cls._instance._cache_timestamp = None

    def __call__(self, request: HttpRequest) -> HttpResponse:
        from core.models import Tenant

        host = request.get_host().split(":")[0]  # Strip port

        # MadeFlow landing page — route before tenant lookup
        madeflow = settings.MADEFLOW_DOMAIN

        # www is niet canoniek: permanent (301) door naar de apex, zodat de
        # marketingsite niet als duplicate content op www.madeflow.nl indexeert.
        # Pad + querystring blijven behouden; de apex serveert altijd https
        # (Cloudflare 'Always Use HTTPS'), dus we forceren het schema hier.
        if host == f"www.{madeflow}":
            return redirect(f"https://{madeflow}{request.get_full_path()}", permanent=True)

        if host in {madeflow, *settings.LANDING_HOSTS}:
            request.urlconf = "bakery_backoffice.urls_landing"  # type: ignore[attr-defined]
            request.tenant = None  # type: ignore[attr-defined]
            return self.get_response(request)

        domain_map = self._get_domain_map()
        match = domain_map.get(host)

        if match:
            tenant_pk, urlconf = match
            try:
                tenant = Tenant.objects.get(pk=tenant_pk)
            except Tenant.DoesNotExist:
                TenantRoutingMiddleware.invalidate_cache()
                return HttpResponseNotFound("Unknown domain")
            if not tenant.is_active or (host, urlconf) not in tenant_routes(tenant):
                # Vangnet: net gedeactiveerde tenant kan nog in de cache (300s) zitten.
                TenantRoutingMiddleware.invalidate_cache()
                return HttpResponseNotFound("Unknown domain")
            request.tenant = tenant  # type: ignore[attr-defined]
            request.urlconf = urlconf  # type: ignore[attr-defined]
            return self.get_response(request)

        if host not in ("localhost", "127.0.0.1", "testserver"):
            return HttpResponseNotFound("Unknown domain")

        # No custom domains configured or dev host — fallback to first active tenant
        request.tenant = Tenant.objects.filter(is_active=True).first()  # type: ignore[attr-defined]
        return self.get_response(request)

    def _get_domain_map(self) -> dict[str, tuple[int, str]]:
        """Build {host: (tenant_pk, urlconf)} lookup, cached for CACHE_TTL seconds.

        Registers domains per tenant:
        - Staging: {slug}.madeflow.nl + {slug}-backoffice.madeflow.nl +
          {slug}-kassa.madeflow.nl (always)
        - Custom: based on tenant.domain + hosting_mode (when domain is set),
          inclusief kassa.{domain} voor de POS-webapp
        """
        from core.models import Tenant

        now = time.time()
        if self._domain_map is None or (now - (self._cache_timestamp or 0)) > self.CACHE_TTL:
            tenants = list(Tenant.objects.filter(is_active=True))
            self._domain_map = unique_domain_map(tenants)
            self._has_custom_domains = any(tenant.domain for tenant in tenants)
            self._cache_timestamp = now

        return self._domain_map


class WriteLockMiddleware:
    """
    Middleware that blocks write operations (POST/PUT/PATCH/DELETE) when
    maintenance mode is active, except for maintenance routes.

    Safe methods (GET/HEAD/OPTIONS) are always allowed.
    """

    # HTTP methods that are considered "writes"
    WRITE_METHODS = ["POST", "PUT", "PATCH", "DELETE"]

    # Paths that are always allowed even when locked (maintenance routes)
    ALLOWED_PATHS = [
        "/admin/login/",
        "/admin/logout/",
        "/admin/maintenance/",
        "/admin/maintenance/purge/",
        "/admin/maintenance/sync/",
    ]

    # Path prefixes that are always allowed
    ALLOWED_PREFIXES = [
        "/static/",
        "/media/",
        "/admin/jsi18n/",  # Django admin JS i18n
        "/admin/login/",  # Admin login
        "/admin/logout/",  # Admin logout
    ]

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        # Check if writes are locked for the current tenant
        tenant = getattr(request, "tenant", None)
        if tenant and is_write_locked(tenant) and request.method in self.WRITE_METHODS:
            # Check if this is an allowed path
            if not self._is_allowed_path(request.path):
                return self._block_request(request)

        response = self.get_response(request)
        return response

    def _is_allowed_path(self, path: str) -> bool:
        """Check if a path is allowed even when writes are locked."""
        # Check exact paths
        if path in self.ALLOWED_PATHS:
            return True

        # Check prefixes
        for prefix in self.ALLOWED_PREFIXES:
            if path.startswith(prefix):
                return True

        # Check if it's a maintenance admin action
        if path.startswith("/admin/maintenance/"):
            return True

        return False

    def _block_request(self, request: HttpRequest) -> HttpResponse:
        """Block a write request and return appropriate response."""
        # Check if this is an AJAX/API request (JSON expected)
        if (
            request.headers.get("Content-Type", "").startswith("application/json")
            or request.headers.get("Accept", "").startswith("application/json")
            or request.path.startswith("/api/")
        ):
            # Return JSON error
            return JsonResponse(
                {
                    "detail": "System is in maintenance mode (read-only). Writes are temporarily disabled.",
                    "code": "WRITE_LOCKED",
                },
                status=423,  # 423 Locked
            )

        # HTML request - redirect with message
        messages.error(
            request,
            "Systeem staat in onderhoud (read-only). Schrijfacties zijn tijdelijk uitgeschakeld.",
        )

        # Try to redirect back to referer, or admin index
        referer = request.META.get("HTTP_REFERER")
        if referer and referer.startswith(request.build_absolute_uri("/")):
            return redirect(referer)

        # Fallback to admin index
        return redirect("/")


class DemoReadOnlyMiddleware:
    """
    Block all write operations and admin access on demo tenant domains.

    Also auto-logs in unauthenticated visitors as the demo user so they
    can browse the backoffice without seeing a login screen.

    Zoekmachines blijven weg: ``/robots.txt`` verbiedt alles en elke response draagt
    ``X-Robots-Tag: noindex, nofollow``. Anders logt een crawler automatisch in en
    loopt hij de hele demo af (1 dec 2026: vooral Google, een nacht lang exportalarmen).
    """

    ROBOTS_TXT = "User-agent: *\nDisallow: /\n"

    WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        # Check tenant.is_demo (set by TenantRoutingMiddleware) instead of
        # a hardcoded domain list. This ensures demo protection works on
        # both custom domains and staging domains automatically.
        tenant = getattr(request, "tenant", None)
        self._check_shared_session(request)
        if not tenant or not tenant.is_demo:
            return self.get_response(request)

        if request.path == "/robots.txt":
            response: HttpResponse = HttpResponse(self.ROBOTS_TXT, content_type="text/plain")
        else:
            response = self._demo_response(request)
        response["X-Robots-Tag"] = "noindex, nofollow"
        return response

    def _demo_response(self, request: HttpRequest) -> HttpResponse:
        # Block Django admin entirely (all methods) — admin has its own
        # forms that can bypass middleware write checks.
        if request.path.startswith("/admin/"):
            return redirect("/")

        # Auto-login: if user is not authenticated, log in as demo user
        if not request.user.is_authenticated:
            self._auto_login(request)

        # Block write methods (with whitelist for demo-specific endpoints)
        if request.method in self.WRITE_METHODS:
            from core.demo_schrijven import demo_schrijven_toegestaan

            if not demo_schrijven_toegestaan(getattr(request, "urlconf", None), request.path):
                return self._block_write(request)

        return self.get_response(request)

    def _auto_login(self, request: HttpRequest) -> None:
        """Log alleen in met een begrensde gedeelde identiteit voor deze demo-tenant."""
        from django.contrib.auth import login

        from core.logging import get_logger
        from core.services.demo_identity import DemoIdentityError, get_demo_user

        try:
            user = get_demo_user(getattr(request, "tenant", None), require_membership=True)
        except DemoIdentityError:
            get_logger(__name__).warning("demo_auto_login_identity_rejected")
            return
        if user is not None:
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            if request.user.is_authenticated:
                request.session["_shared_demo_user_id"] = user.pk

    def _check_shared_session(self, request: HttpRequest) -> None:
        """Hercontroleer gemarkeerde sessies en oude gedeelde sessies op een demo-host."""
        from django.contrib.auth import logout

        from accounts.services.session_security import forget_request_user
        from core.services.demo_identity import DemoIdentityError, get_demo_user

        tenant = getattr(request, "tenant", None)
        marker = getattr(request, "session", {}).get("_shared_demo_user_id")
        legacy = (
            tenant is not None
            and tenant.is_demo
            and request.user.is_authenticated
            and request.user.username == getattr(settings, "DEMO_AUTO_LOGIN_USERNAME", "")
        )
        if marker is None and not legacy:
            return
        try:
            user = get_demo_user(tenant, require_membership=True)
        except DemoIdentityError:
            user = None
        if user is None or user.pk != request.user.pk or (marker is not None and marker != user.pk):
            logout(request)
            forget_request_user(request)
        else:
            request.session["_shared_demo_user_id"] = user.pk

    def _block_write(self, request: HttpRequest) -> HttpResponse:
        """Return appropriate response for blocked write requests."""
        if (
            request.headers.get("Content-Type", "").startswith("application/json")
            or request.headers.get("Accept", "").startswith("application/json")
            or request.path.startswith("/api/")
        ):
            uitleg = "Dit is een demo-omgeving. Wijzigingen worden niet opgeslagen."
            # "error" naast "detail": de schermen tonen data.error, anders alleen "Fout".
            return JsonResponse({"detail": uitleg, "error": uitleg}, status=403)

        # Redirect back with demo flag so the banner shows
        referer = request.META.get("HTTP_REFERER")
        if referer and referer.startswith(request.build_absolute_uri("/")):
            sep = "&" if "?" in referer else "?"
            return redirect(f"{referer}{sep}demo=1")

        return redirect("/?demo=1")


class CSPMiddleware:
    """Voegt Content-Security-Policy header toe als CSP_HEADER in settings staat.

    Geen externe dependency nodig. Configureer in deploy.py:
        CSP_HEADER = "default-src 'self'; script-src 'self' ..."
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response
        self.csp_header: str = getattr(settings, "CSP_HEADER", "")

    def __call__(self, request: HttpRequest) -> HttpResponse:
        response = self.get_response(request)
        # Een view die zelf een CSP zet (winkelpagina via de proxy) houdt die.
        if self.csp_header and "Content-Security-Policy" not in response:
            response["Content-Security-Policy"] = self.csp_header
        return response
