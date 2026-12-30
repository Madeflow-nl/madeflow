"""Token-based flows: axes lockout, reminder activate, demo + shop auto-login."""

from __future__ import annotations

from typing import Any

from django.contrib.auth import login
from django.contrib.auth.models import User
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.dates import WEEKDAYS
from django.views.decorators.http import require_GET
from django_ratelimit.decorators import ratelimit

from accounts.models import CustomerAccount
from core.bot_user_agent import is_script_of_crawler
from core.logging import get_logger
from core.services.activity_log import log_activity

logger = get_logger(__name__)


def axes_lockout_response(
    request: HttpRequest, credentials: dict[str, Any] | None = None, *args: Any, **kwargs: Any
) -> HttpResponse:
    """Lockout response voor django-axes. Shop-pad krijgt webshop-stijl, rest backoffice."""
    minutes_remaining = _axes_cooloff_minutes_remaining(request)
    context = {
        "minutes_remaining": minutes_remaining,
        "minutes_word": "minuut" if minutes_remaining == 1 else "minuten",
    }
    template = (
        "shop/account/lockout.html" if request.path.startswith("/account/") else "auth/lockout.html"
    )
    return render(request, template, context, status=429)


def _axes_cooloff_minutes_remaining(request: HttpRequest) -> int:
    """Hoeveel minuten moet de gebruiker nog wachten? Min 1, max cooloff-instelling."""
    from datetime import timedelta

    from axes.models import AccessAttempt
    from django.conf import settings
    from django.utils import timezone

    from accounts.axes_helpers import get_client_ip

    cooloff_hours = float(getattr(settings, "AXES_COOLOFF_TIME", 1))
    fallback = max(1, int(cooloff_hours * 60))

    ip = get_client_ip(request)
    if not ip:
        return fallback

    latest = AccessAttempt.objects.filter(ip_address=ip).order_by("-attempt_time").first()
    if not latest:
        return fallback

    expires = latest.attempt_time + timedelta(hours=cooloff_hours)
    remaining_seconds = (expires - timezone.now()).total_seconds()
    if remaining_seconds <= 0:
        return 1
    return max(1, int(remaining_seconds / 60) + (1 if remaining_seconds % 60 else 0))


# DEPRECATED: stille achterdeur voor opt-in-links in al verzonden welkomstmails
# (oud reminder_unsubscribe_token). De welkomstmail-opt-in omzetten naar het
# Customer-token is een follow-up (vergt een nieuw opt-in-endpoint); opruimen via
# tracker-item f488 (~30 dagen na live).
@require_GET
@ratelimit(key="ip", rate="30/m", method="GET", block=True)  # type: ignore[untyped-decorator]
def reminder_activate_view(request: HttpRequest, token: str) -> HttpResponse:
    """Activate order reminder via token from consumer welcome email."""

    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        account = CustomerAccount.objects.get(
            reminder_unsubscribe_token=token,
            tenant=tenant,
            is_active=True,
        )
    except CustomerAccount.DoesNotExist:
        return render(request, "shop/account/herinnering_activeren.html", {"found": False})

    # Already has reminders set
    if account.reminder_days:
        dag_idx = account.reminder_days[0] if account.reminder_days else 0
        return render(
            request,
            "shop/account/herinnering_activeren.html",
            {
                "found": True,
                "already_set": True,
                "dagnaam": WEEKDAYS[dag_idx],
                "unsubscribe_url": reverse(
                    "shop-unsubscribe", kwargs={"token": str(account.reminder_unsubscribe_token)}
                ),
            },
        )

    # Parse dag parameter
    try:
        dag = int(request.GET.get("dag", ""))
        if dag < 0 or dag > 6:
            raise ValueError
    except (ValueError, TypeError):
        dag = 2  # fallback: woensdag

    account.reminder_days = [dag]
    account.save(update_fields=["reminder_days"])

    return render(
        request,
        "shop/account/herinnering_activeren.html",
        {
            "found": True,
            "already_set": False,
            "dagnaam": WEEKDAYS[dag],
            "unsubscribe_url": reverse(
                "shop-unsubscribe", kwargs={"token": str(account.reminder_unsubscribe_token)}
            ),
        },
    )


def _demo_link_expired(request: HttpRequest) -> HttpResponse:
    """Uniforme weiger-respons voor demo-login (lekt niet welke check faalde)."""
    return render(request, "accounts/demo_link_expired.html", status=400)


@require_GET
@ratelimit(key="ip", rate="30/m", method="GET", block=True)  # type: ignore[untyped-decorator]
def demo_auto_login(request: HttpRequest, token: str) -> HttpResponse:
    """One-click login via signed token for demo invites.

    Hardened: vereist scope-claim "demo", een actieve niet-superuser, een
    token jonger dan 7 dagen, plus ratelimit. Het token is gebonden aan de
    tenant van deze host en aan de wachtwoordstand van de user (ISO-3, zie
    accounts/services/demo_login.py). Elke weigering toont een neutrale
    verlopen/ongeldig-pagina (geen info-leak over welke check faalde).
    """
    from django.core import signing

    from accounts.services.demo_login import resolve_demo_login_token

    try:
        user, data = resolve_demo_login_token(token, getattr(request, "tenant", None))
    except signing.BadSignature:  # SignatureExpired is een subklasse
        return _demo_link_expired(request)

    login(request, user, backend="django.contrib.auth.backends.ModelBackend")

    # Meter (COMMIT_07b): leg het 'backoffice'-event vast, best-effort en tenant-scoped.
    # Een gemanipuleerd/cross-tenant iid levert geen invite en dus geen event.
    from core.models import DemoInviteEvent
    from core.services.demo_events import record_demo_event, resolve_invite

    invite = resolve_invite(tenant=getattr(request, "tenant", None), invite_id=data.get("iid"))
    record_demo_event(invite=invite, event_type=DemoInviteEvent.Type.BACKOFFICE)

    return redirect("/")


SHOP_AUTO_LOGIN_MAX_AGE = 48 * 3600  # 48 uur


def make_shop_auto_login_token(user_id: int) -> str:
    """Genereer een signed token voor auto-login in de webshop (48u geldig)."""
    from django.core import signing

    return signing.dumps({"uid": user_id, "scope": "shop"})


@ratelimit(key="ip", rate="30/m", method="GET", block=True)  # type: ignore[untyped-decorator]
def shop_auto_login(request: HttpRequest, token: str) -> HttpResponse:
    """One-click login via signed token voor bestelherinnering emails."""
    from django.core import signing

    try:
        data = signing.loads(token, max_age=SHOP_AUTO_LOGIN_MAX_AGE)
    except (signing.BadSignature, signing.SignatureExpired):
        return redirect("shop-login")

    if data.get("scope") != "shop":
        return redirect("shop-login")

    try:
        user = User.objects.get(pk=data["uid"])
    except User.DoesNotExist:
        return redirect("shop-login")

    account = getattr(user, "customeraccount", None)
    if not account or not account.is_active:
        return redirect("shop-login")

    if hasattr(request, "tenant") and account.tenant_id != request.tenant.pk:
        return redirect("shop-login")

    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    if request.method == "GET":  # een HEAD is een scanner die de link controleert, geen klik
        _log_ingelogd_via_link(account, request.META.get("HTTP_USER_AGENT", ""))

    # Optioneel doel via whitelist (?doel=instellingen). Onbekend/leeg/ongeldig
    # valt veilig terug op shop-products; alleen interne route-aliassen, dus
    # geen open-redirect (Form weert vrije waarden).
    from accounts.forms import MagicLinkDoelForm

    doel_form = MagicLinkDoelForm(request.GET)
    if doel_form.is_valid() and doel_form.cleaned_data.get("doel") == "instellingen":
        return redirect("shop-settings")
    return redirect("shop-products")


def _log_ingelogd_via_link(account: CustomerAccount, user_agent: str) -> None:
    """Leg de login via de mail-link vast voor de klant-tijdlijn. Fail-open.

    Het token kent het mailtype niet, dus dat wordt niet vastgelegd. Geen request
    meegegeven: de tijdlijn-bron bewaart geen IP-adres (privacy, plan klant-tijdlijn).
    Een script of mail-scanner die de link opent (lege of bekende bot-user-agent) wordt
    niet vastgelegd, anders zegt de tijdlijn dat de klant binnenkwam terwijl hij dat niet
    deed. Scanners met een gewone browser-user-agent zijn zo niet te onderscheiden.
    """
    if is_script_of_crawler(user_agent):
        return
    try:
        log_activity(
            tenant=account.tenant,
            actor=account.user,
            action="webshop_ingelogd_via_link",
            target_type="customer",
            target_id=account.customer_id,
            target_label=account.customer.name or account.user.username,
        )
    except Exception:  # noqa: BLE001 - loggen mag de auth-ingang nooit breken
        logger.warning("auto_login_activity_failed", account_id=account.pk, exc_info=True)


MAGIC_LOGIN_MAX_AGE = 15 * 60  # 15 minuten - kort venster voor een inloglink


def make_magic_login_token(user_id: int) -> str:
    """Genereer een signed token voor een webshop-inloglink (15 min geldig).

    Aparte scope "magic" en kort venster, los van het 48u-bestelherinnering-
    token (shop_auto_login). Stateless signed token; binnen 15 min herbruikbaar.
    """
    from django.core import signing

    return signing.dumps({"uid": user_id, "scope": "magic"})


@ratelimit(key="ip", rate="30/m", method="GET", block=True)  # type: ignore[untyped-decorator]
def magic_login(request: HttpRequest, token: str) -> HttpResponse:
    """Login via de e-mail-inloglink (magic link). 15 min geldig, scope "magic"."""
    from django.core import signing

    try:
        data = signing.loads(token, max_age=MAGIC_LOGIN_MAX_AGE)
    except (signing.BadSignature, signing.SignatureExpired):
        return redirect("shop-login")

    if data.get("scope") != "magic":
        return redirect("shop-login")

    try:
        user = User.objects.get(pk=data["uid"])
    except User.DoesNotExist:
        return redirect("shop-login")

    account = getattr(user, "customeraccount", None)
    if not account or not account.is_active:
        return redirect("shop-login")

    if hasattr(request, "tenant") and account.tenant_id != request.tenant.pk:
        return redirect("shop-login")

    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    # Zelfde landing als inloggen met wachtwoord (shop_auth.shop_login).
    return redirect("shop-orders")
