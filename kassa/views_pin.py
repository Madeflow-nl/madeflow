"""Kassa auth-views (kassa.<tenant>): volledige login + pincode-ontgrendelen.

Aparte module zodat `kassa/views.py` (POS-afrekenen) niet verder groeit. Beide
zijn PRE-auth (ze loggen de medewerker juist in), dus geen
`@login_required`/`@role_required`. De pin-ontgrendel-view leunt op de
device-gate + lockout in `verify_pin` plus een IP-rem; de login-view zet bij
"onthoud mij" een lange sessie + vertrouwt het apparaat (device-enroll).

Geen toetsenblok-UI hier (COMMIT_6); een kale form-POST volstaat. Bij succes
een echte sessie-switch (`login()`) zodat de volgende kassahandeling op naam
van de juiste medewerker staat.
"""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING, Any

from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib.auth.views import LoginView
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.translation import gettext, ngettext
from django_ratelimit.decorators import ratelimit

from accounts.services.session_security import KASSA_PIN_SESSION_KEY
from accounts.services.totp_scope import kassa_password_session_needs_totp
from accounts.views.backoffice_crud import render_staff_password_set
from core.mixins import role_required
from core.models import TenantStaff
from kassa.forms import PinSetForm, PinUnlockForm, RememberMeAuthenticationForm, WieForm
from kassa.services.device_trust import (
    DEVICE_TOKEN_COOKIE,
    REMEMBER_ME_SECONDS,
    bind_session_to_device,
    enroll_device,
    get_active_device,
    is_trusted,
    may_enroll,
    set_device_cookie,
)
from kassa.services.pin_auth import (
    PIN_LOCKOUT_THRESHOLD,
    register_pin_set_attempt,
    set_pin,
    tenant_pin_locked,
    verify_pin,
    wie_tegels,
)

if TYPE_CHECKING:
    from django.http import HttpRequest, HttpResponse

    from kassa.models import KassaTrustedDevice

# Literale kassa-paden (kassa.urls is de host-root-urlconf, geen namespace -
# de app gebruikt overal "/" en "/login/", zie kassa/urls.py LoginView/Logout).
_LANDING_PATH = "/"
_LOGIN_PATH = "/login/"
_PIN_SET_PATH = "/pin/set/"
_PIN_UNLOCK_PATH = "/pin/unlock/"
_DEVICE_TRUST_PATH = "/apparaat/vertrouwen/"
# "Onthoud mij" van een wachtwoordlogin die nog de tweede factor moet halen (ISO-2):
# het apparaat wordt pas na TOTP-verificatie vertrouwd, in `device_trust_after_2fa`.
_TRUST_AFTER_2FA_KEY = "_kassa_vertrouw_na_2fa"


class KassaLoginView(LoginView):
    """Volledige kassa-login met "onthoud mij op dit apparaat".

    Subclass van Django's `LoginView` (die de `next`-redirect al via
    `url_has_allowed_host_and_scheme` valideert). Bij het vinkje: lange sessie
    (90 dagen) + apparaat vertrouwen (device-enroll, token in een
    Secure/HttpOnly-cookie). Zonder vinkje: sessie weg bij browser-close.
    """

    template_name = "kassa/login.html"
    authentication_form = RememberMeAuthenticationForm
    next_page = _LANDING_PATH
    redirect_authenticated_user = True

    def get(self, request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        # Voordeur op een vertrouwd apparaat: niet-ingelogd -> meteen het
        # pin-ontgrendelscherm (de dagelijkse flow), niet de volledige login.
        # `?wachtwoord=1` (de "Inloggen met wachtwoord"-link op het pin-scherm)
        # slaat dit over zodat de wachtwoord-login altijd bereikbaar blijft.
        if (
            not request.user.is_authenticated
            and "wachtwoord" not in request.GET
            and self._device_trusted()
        ):
            return redirect(_PIN_UNLOCK_PATH)
        return super().get(request, *args, **kwargs)

    def _device_trusted(self) -> bool:
        tenant = getattr(self.request, "tenant", None)
        if tenant is None:
            return False
        return is_trusted(tenant, self.request.COOKIES.get(DEVICE_TOKEN_COOKIE, ""))

    def form_valid(self, form: Any) -> HttpResponse:
        # super() logt in en bouwt de (gevalideerde) redirect.
        response = super().form_valid(form)
        if form.cleaned_data.get("remember_me"):
            self.request.session.set_expiry(REMEMBER_ME_SECONDS)
            if kassa_password_session_needs_totp(self.request):
                # Eerst de tweede factor (de TOTP-gate onderschept de redirect),
                # pas daarna dit apparaat vertrouwen (ISO-2).
                self.request.session[_TRUST_AFTER_2FA_KEY] = True
                response["Location"] = _DEVICE_TRUST_PATH
                return response
            _enroll_this_device(self.request, response)
            # On-ramp: een vertrouwd apparaat zonder pincode -> meteen er een
            # laten kiezen (mockup scherm 2 "direct na de eerste login"). De
            # device-cookie staat al op `response`, dus alleen de bestemming
            # omzetten (geen nieuwe respons, anders verliezen we de cookie).
            if _needs_pin_setup(self.request):
                response["Location"] = _PIN_SET_PATH
        else:
            self.request.session.set_expiry(0)  # weg bij browser-close
        return response


def _needs_pin_setup(request: HttpRequest) -> bool:
    """True als de ingelogde medewerker (incl. eigenaar) nog geen pincode heeft.

    Iedereen met een TenantStaff voor deze bakkerij bedient de kassa en mag
    dus een pincode kiezen - ook de eigenaar (bij een eenmansbakkerij is die
    zelf de kassa). Een platform-superuser zonder staff hier valt vanzelf af
    (geen staff-record). Niet geforceerd, wel aangeboden.
    """
    user = request.user
    if not isinstance(user, User):
        return False
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return False
    staff = TenantStaff.objects.filter(tenant=tenant, user=user).first()
    return staff is not None and not staff.pin_hash


def _enroll_this_device(request: HttpRequest, response: HttpResponse) -> None:
    """Vertrouw het huidige apparaat: enroll + zet de device-token-cookie."""
    tenant = getattr(request, "tenant", None)
    user = request.user
    if tenant is None or not isinstance(user, User):
        return  # fail-closed: alleen een echte ingelogde user enrollen
    if not may_enroll(tenant, user):
        return  # superuser zonder staff hier: wel inloggen, geen vertrouwd apparaat
    raw_token = secrets.token_urlsafe(32)
    device = enroll_device(
        tenant,
        user,
        raw_token,
        user_agent=request.META.get("HTTP_USER_AGENT", "")[:255],
        request=request,
    )
    bind_session_to_device(request, device)
    set_device_cookie(response, raw_token)


@login_required
def device_trust_after_2fa(request: HttpRequest) -> HttpResponse:
    """Rond "onthoud mij" af na de tweede factor (ISO-2).

    Alleen bereikbaar voorbij de TOTP-gate, en alleen effectief als de eigen
    wachtwoordlogin van deze sessie om vertrouwen vroeg (sessievlag), zodat een
    losse GET geen apparaat kan laten vertrouwen.
    """
    response = redirect(_LANDING_PATH)
    if request.session.pop(_TRUST_AFTER_2FA_KEY, False):
        _enroll_this_device(request, response)
        if _needs_pin_setup(request):
            response["Location"] = _PIN_SET_PATH
    return response


def _is_locked(device: KassaTrustedDevice) -> bool:
    """True zolang het toestel in de pincode-lockout-cooldown zit."""
    return device.unlock_locked_until is not None and device.unlock_locked_until > timezone.now()


def _unlock_error(device: KassaTrustedDevice) -> str:
    """Foutmelding met resterende pogingen (leeg als het toestel vergrendeld is)."""
    if _is_locked(device):
        return ""  # het lock-scherm spreekt voor zich
    remaining = max(0, PIN_LOCKOUT_THRESHOLD - device.failed_unlock_attempts)
    return ngettext(
        "Onjuiste pincode - nog %(aantal)s poging.",
        "Onjuiste pincode - nog %(aantal)s pogingen.",
        remaining,
    ) % {"aantal": remaining}


@ratelimit(key="ip", rate="30/m", method="POST", block=True)  # type: ignore[untyped-decorator]
def pin_unlock(request: HttpRequest) -> HttpResponse:
    """Lock-scherm: toon + verwerk het pincode-ontgrendelen op een vertrouwd apparaat.

    GET rendert het slot; POST verwerkt de pincode. Buitendeur = `PinUnlockForm`
    (6 cijfers), de service `verify_pin` doet de device-gate, de lockout en de
    staff-resolutie. Geen vertrouwd apparaat -> geen pin-scherm, alleen de
    volledige login (fail-closed). Bij een match: `login()` + door naar de kassa;
    anders her-render met de fout/vergrendeld-staat.
    """
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return redirect(_LOGIN_PATH)
    device = get_active_device(tenant, request.COOKIES.get(DEVICE_TOKEN_COOKIE, ""))
    if device is None:
        return redirect(_LOGIN_PATH)  # onvertrouwd apparaat -> volledige login

    error_msg = ""
    tegels = wie_tegels(tenant)
    wie = WieForm(request.GET)
    gekozen = _gekozen_tegel(tegels, wie.cleaned_data["wie"] if wie.is_valid() else None)
    if request.method == "POST":
        form = PinUnlockForm(request.POST, tenant=tenant)
        if form.is_valid():
            staff_id = form.cleaned_data.get("staff_id")
            gekozen = _gekozen_tegel(tegels, staff_id)
            user = verify_pin(request, tenant, form.cleaned_data["pin"], staff_id=staff_id)
            if user is not None:
                # verify_pin levert de user buiten authenticate() om, dus backend expliciet.
                login(request, user, backend="django.contrib.auth.backends.ModelBackend")
                bind_session_to_device(request, device)
                # Alleen deze sessie (pincode op een vertrouwd toestel) slaat de
                # TOTP-gate op de kassa-host over (ISO-2).
                request.session[KASSA_PIN_SESSION_KEY] = True
                return redirect(_LANDING_PATH)
            device.refresh_from_db()
            error_msg = _unlock_error(device)
        else:
            error_msg = gettext("Voer je pincode van 6 cijfers in.")

    # Ook de rem per bakkerij toont het slot; anders zag een medewerker met de juiste
    # pincode "Onjuiste pincode - nog 5 pogingen" (koude blik 22 okt).
    tenant_locked = tenant_pin_locked(tenant)
    locked = _is_locked(device) or tenant_locked
    context = {
        "locked": locked,
        "tenant_locked": tenant_locked,
        "error_msg": "" if locked else error_msg,
        # "Wie ben je?" (K5b): eerst de tegels, na een keuze het pinpad bij die naam.
        "wie_tegels": tegels,
        "gekozen": gekozen,
    }
    return render(request, "kassa/pin_unlock.html", context)


def _gekozen_tegel(tegels: list[dict[str, object]], wie: int | None) -> dict[str, object] | None:
    """De gekozen tegel; alleen een tegel van deze zaak telt, anders weer de namen."""
    if wie is None:
        return None
    return next((t for t in tegels if t["id"] == wie), None)


def _first_form_error(form: PinSetForm) -> str:
    """Eerste formfout als platte tekst voor het lock-scherm (geen veld-detail)."""
    for field_errors in form.errors.values():
        if field_errors:
            return str(field_errors[0])
    return gettext("Controleer je pincode.")


@login_required
@role_required(TenantStaff.ROLE_CASHIER)
def pin_set(request: HttpRequest) -> HttpResponse:
    """Pincode-instellen-scherm: de ingelogde medewerker kiest zijn eigen pincode.

    GET rendert het twee-staps-scherm (invoer -> herhaal); POST valideert via
    `PinSetForm` (6 cijfers, pin == herhaling, uniek-per-tenant) en zet de pincode
    via `set_pin` (fail-closed vangnet). Buitendeur + service delen de uniek-check
    (`pin_collision`). Bij een botsing of mismatch: her-render met de melding.
    """
    tenant = getattr(request, "tenant", None)
    user = request.user
    if tenant is None or not isinstance(user, User):
        return redirect(_LOGIN_PATH)
    staff = TenantStaff.objects.filter(tenant=tenant, user=user).first()
    if staff is None:
        return redirect(_LANDING_PATH)

    error_msg = ""
    if request.method == "POST":
        if not register_pin_set_attempt(staff, request):
            error_msg = gettext("Te veel pogingen. Probeer het over een uur nog eens.")
            return render(request, "kassa/pin_set.html", {"error_msg": error_msg}, status=429)
        form = PinSetForm(request.POST, tenant=tenant, staff=staff)
        if form.is_valid():
            set_pin(staff, form.cleaned_data["pin"], request=request)
            return redirect(_LANDING_PATH)
        error_msg = _first_form_error(form)

    return render(request, "kassa/pin_set.html", {"error_msg": error_msg})


@ratelimit(key="ip", rate="30/m", block=True)  # type: ignore[untyped-decorator]
def password_set(request: HttpRequest, uidb64: str, token: str) -> HttpResponse:
    """Wachtwoord instellen op de kassa-host (cashier/employee-onboarding, COMMIT_6).

    Hergebruikt de gedeelde set-wachtwoord-kern (`render_staff_password_set`):
    token-verificatie + tenant-isolatie + `ShopPasswordSetForm` (`validate_password`)
    + login. Host-specifiek alleen het kassa-template + de kassa-landing als
    bestemming, zodat de medewerker meteen in zijn werkplek staat.
    """
    return render_staff_password_set(
        request,
        uidb64,
        token,
        template="kassa/password_set.html",
        success_url=_LANDING_PATH,
    )
