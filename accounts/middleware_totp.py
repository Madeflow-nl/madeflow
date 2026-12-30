"""TOTP-enforcement: stuur in-scope staff zonder geverifieerde sessie naar 2FA.

Spiegelt het redirect-gate-pattern van ``OnboardingMiddleware``. Hangt ná
``OTPMiddleware`` (die ``request.user.is_verified`` zet) en ná
``TenantRoutingMiddleware`` (die ``request.tenant`` zet). De bestemming na
verificatie wordt in de sessie bewaard (``totp_next``) — niet als URL-param, dus
niet manipuleerbaar en geen ``request.GET``-parsing nodig.
"""

from __future__ import annotations

from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.services.session_security import KASSA_PIN_SESSION_KEY
from accounts.services.totp_scope import kassa_password_session_needs_totp, requires_totp
from accounts.services.totp_trust import device_is_trusted

# Paden die nooit een bestemming na 2FA zijn: de browser haalt ze zelf op.
GEEN_BESTEMMING = frozenset({"/offline-sw.js"})


def is_paginanavigatie(request: HttpRequest) -> bool:
    """Alleen een echte paginanavigatie mag de bestemming na 2FA (``totp_next``) zetten.

    De browser vraagt op de achtergrond ook dingen op terwijl de 2FA-stap open staat,
    zoals de update-check van de service worker (``/offline-sw.js``). Die overschreef
    de bestemming, waarna de kassa na 2FA de broncode van het script toonde (24 nov
    2026). Zonder Sec-Fetch-Mode (oude browser, testclient) telt een GET als navigatie.
    """
    if request.method != "GET" or request.path in GEEN_BESTEMMING:
        return False
    if request.headers.get("Service-Worker"):
        return False
    modus = request.headers.get("Sec-Fetch-Mode")
    return modus is None or modus == "navigate"


class TotpEnforcementMiddleware:
    """Blokkeert backoffice-toegang tot TOTP is geverifieerd voor deze sessie."""

    EXEMPT_PREFIXES = (
        "/login/",
        "/logout/",
        "/account/2fa/",  # de enroll/verify/herstel-pagina's zelf
        "/account/wachtwoord-instellen/",
        "/kassa/",  # cashier logt met PIN in op gedeeld toestel
        # GEEN "/admin/" hier: dat exempte ooit ook de PlatformAdmin-sessie zelf
        # van 2FA (niet alleen de login-pagina), terwijl requires_totp() superusers
        # altijd meeneemt. Een superuser die via /admin/login/ binnenkomt kreeg zo
        # cross-tenant admin-toegang zonder tweede factor (REDTEAM 2026-08-19, R2).
        # De admin-login zelf blijft toegankelijk: requires_totp() geeft al False
        # voor een anonieme/nog-niet-geauthenticeerde request, dus geen redirect-lus.
        "/static/",
        "/media/",
        "/demo-login/",
        "/brandkit-css/",
        "/branding/brandkit.css",
        # Alleen de webhook-routes; /notifications/niet-verzonden/ en de resend-API zijn
        # staff-pagina's met klant-PII en horen achter de 2FA-gate (REDTEAM 2026-08-19, R12).
        "/notifications/webhooks/",
    )

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if self._should_enforce(request):
            if is_paginanavigatie(request):
                request.session["totp_next"] = request.get_full_path()
            return self._redirect_to_gate(request)
        return self.get_response(request)

    def _should_enforce(self, request: HttpRequest) -> bool:
        if not getattr(settings, "TOTP_ENFORCEMENT_ENABLED", True):
            return False  # ops-killswitch / uit in tests
        # De kassa draait op een eigen host (urlconf "kassa.urls") met PIN-login op een
        # gedeeld toestel: een sessie uit pincode-ontgrendeling op een vertrouwd toestel
        # krijgt geen TOTP-stap. Een wachtwoordlogin op die host wel (ISO-2).
        if getattr(request, "urlconf", None) == "kassa.urls":
            if getattr(request, "session", {}).get(KASSA_PIN_SESSION_KEY):
                return False
            if any(request.path.startswith(prefix) for prefix in self.EXEMPT_PREFIXES):
                return False
            return kassa_password_session_needs_totp(request)
        if any(request.path.startswith(prefix) for prefix in self.EXEMPT_PREFIXES):
            return False
        if not requires_totp(request):
            return False
        if request.user.is_verified():  # type: ignore[union-attr]
            return False
        # Vertrouwd apparaat (geldige signed cookie) slaat de verify-stap over.
        return not device_is_trusted(request, request.user)  # type: ignore[arg-type]

    def _redirect_to_gate(self, request: HttpRequest) -> HttpResponse:
        has_device = TOTPDevice.objects.filter(user=request.user, confirmed=True).exists()
        return redirect("totp-verify" if has_device else "totp-enroll")
