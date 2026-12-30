"""Webshop authentication views: login, logout, password forgot/set."""

from __future__ import annotations

from typing import Any

from axes.decorators import axes_dispatch
from axes.handlers.proxy import AxesProxyHandler
from axes.helpers import get_lockout_response
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme, urlsafe_base64_decode
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from accounts.forms import (
    MagicLinkRequestForm,
    ShopLoginForm,
    ShopPasswordForgotForm,
    ShopPasswordSetForm,
)
from accounts.services import send_password_link
from accounts.services.magic_link import send_magic_link
from api.turnstile import verify_turnstile


@axes_dispatch  # type: ignore[untyped-decorator]
def shop_login(request: HttpRequest) -> HttpResponse:
    """Login voor webshop-klanten."""
    next_url = request.GET.get("next", "")
    tenant = getattr(request, "tenant", None)
    context: dict[str, str | bool] = {
        "next": next_url,
        # Bepaalt of login.html de inloglink-optie toont (primair) naast wachtwoord.
        "magic_link_enabled": bool(tenant and tenant.magic_link_enabled),
    }

    if request.method != "POST":
        return render(request, "shop/account/login.html", context)

    form = ShopLoginForm(request.POST, tenant=tenant)
    if not form.is_valid():
        context["error"] = _("Vul e-mailadres en wachtwoord in.")
        return render(request, "shop/account/login.html", context)

    d = form.cleaned_data

    # axes_dispatch keurt de ruwe POST (waar 'username' voorrang heeft); hier nog eens
    # met exact de credentials die authenticate() telt, zodat een extra veld de
    # lockout-sleutel niet kan verleggen (AUTH-01).
    credentials = {"username": d["email"]}
    if not AxesProxyHandler.is_allowed(request, credentials):
        geblokkeerd: HttpResponse = get_lockout_response(request, credentials=credentials)
        return geblokkeerd

    # 1. Turnstile validatie (externe API, blijft in view)
    if not verify_turnstile(d["turnstile_token"]):
        context["error"] = _("Bot-verificatie mislukt.")
        return render(request, "shop/account/login.html", context, status=403)

    # 2. Authenticate (axes trackt pogingen via signals)
    user = authenticate(request, username=d["email"], password=d["password"])

    if user is None:
        context["error"] = _("Onjuist e-mailadres of wachtwoord.")
        return render(request, "shop/account/login.html", context)

    # 3+4. CustomerAccount van deze tenant. Zelfde antwoord als een fout wachtwoord,
    # anders is dit formulier een wachtwoord-orakel voor staff/superusers (AUTH-01).
    account = getattr(user, "customeraccount", None)
    if account is None or account.tenant != tenant:
        context["error"] = _("Onjuist e-mailadres of wachtwoord.")
        return render(request, "shop/account/login.html", context)

    # 5. is_active check
    if not account.is_active:
        context["error"] = _("Account tijdelijk geblokkeerd.")
        return render(request, "shop/account/login.html", context)

    # 6. Inloggen
    login(request, user)

    # 7. Redirect (validated against open redirect, blijft in view)
    redirect_url = d["next"] or next_url or "/account/bestellingen/"
    if not url_has_allowed_host_and_scheme(
        url=redirect_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        redirect_url = "/account/bestellingen/"
    return redirect(redirect_url)


@require_POST
def shop_logout(request: HttpRequest) -> HttpResponse:
    """Uitloggen en redirect naar homepage."""
    logout(request)
    return redirect("/")


@ratelimit(key="ip", rate="5/h", method="POST", block=True)  # type: ignore[untyped-decorator]
def shop_password_forgot(request: HttpRequest) -> HttpResponse:
    """
    Wachtwoord vergeten: stuurt reset-mail als e-mail bekend is bij deze tenant.
    Altijd dezelfde response (geen informatielekken).
    """
    context: dict[str, str | bool] = {}

    if request.method != "POST":
        return render(request, "shop/account/password_reset.html", context)

    tenant = getattr(request, "tenant", None)
    form = ShopPasswordForgotForm(request.POST, tenant=tenant)
    if form.is_valid():
        email = form.cleaned_data["email"]
        if tenant:
            try:
                user = User.objects.get(
                    username=email,
                    customeraccount__tenant=tenant,
                )
                send_password_link(
                    user.customeraccount, subject=gettext_noop("Wachtwoord herstellen")
                )
            except User.DoesNotExist:
                pass  # Geen informatielekken

    # Altijd dezelfde response (geen informatielekken)
    context["sent"] = True
    context["message"] = _(
        "Als dit e-mailadres bij ons bekend is, ontvang je een e-mail met instructies."
    )
    return render(request, "shop/account/password_reset.html", context)


@ratelimit(key="ip", rate="5/h", method="POST", block=True)  # type: ignore[untyped-decorator]
def shop_magic_link_request(request: HttpRequest) -> HttpResponse:
    """Inloglink aanvragen: mailt een magic link als het e-mailadres bekend is.

    Altijd dezelfde respons (geen account-enumeratie). Alleen bereikbaar als de
    tenant magic-link-login aan heeft staan; anders 404 (route bestaat niet voor
    deze webshop).
    """
    tenant = getattr(request, "tenant", None)
    if tenant is None or not tenant.magic_link_enabled:
        raise Http404("Inloglink-login staat niet aan voor deze webshop.")

    context: dict[str, str | bool] = {}

    if request.method != "POST":
        return render(request, "shop/account/magic_link.html", context)

    form = MagicLinkRequestForm(request.POST, tenant=tenant)
    if form.is_valid():
        send_magic_link(tenant, form.cleaned_data["email"], request=request)

    # Altijd dezelfde response (geen informatielekken). De sent-tekst staat in de
    # template (statisch); zet alleen de vlag.
    context["sent"] = True
    return render(request, "shop/account/magic_link.html", context)


def _invite_error(request: HttpRequest, error: str) -> HttpResponse:
    """Foutstaat van de uitnodigingspagina (ongeldig/verlopen/al gebruikt)."""
    return render(
        request,
        "shop/account/password_reset_confirm.html",
        {
            "token_valid": False,
            "error": error,
            "error_hint": _(
                "Vraag een nieuwe link aan op de bevestigingspagina van je bestelling, "
                "of log in als je al een account hebt."
            ),
        },
        status=400,
    )


@ratelimit(key="ip", rate="30/m", method="POST", block=True)  # type: ignore[untyped-decorator]
def shop_account_setup(request: HttpRequest, token: str) -> HttpResponse:
    """Account aanmaken via de uitnodigingslink uit de bevestigingsmail.

    Dit is de enige plek waar een klantaccount vanuit een bestelling ontstaat:
    alleen wie de mailbox van de klant opent komt hier met een geldig token
    (`docs/audit/REDTEAM_2026-08-19.md` R1). Fail-closed op handtekening, TTL,
    tenant en op een al bestaand account.
    """
    from accounts.services import create_consumer_account, enqueue_consumer_welcome
    from accounts.services.consumer_invite import (
        consumer_welcome_redirect_url,
        load_consumer_invite_order,
    )
    from core.services.activity_log import log_activity

    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return _invite_error(request, _("Ongeldige link."))

    order = load_consumer_invite_order(token, tenant)
    if order is None:
        return _invite_error(request, _("Ongeldige of verlopen link."))

    from accounts.models import CustomerAccount

    if CustomerAccount.objects.filter(customer=order.customer, tenant=tenant).exists():
        return _invite_error(request, _("Er bestaat al een account voor dit e-mailadres."))

    context: dict[str, Any] = {
        "token_valid": True,
        "auth_title": _("Account aanmaken"),
        "form_action": reverse("shop-account-setup", kwargs={"token": token}),
    }

    if request.method != "POST":
        return render(request, "shop/account/password_reset_confirm.html", context)

    form = ShopPasswordSetForm(request.POST, tenant=tenant)
    if not form.is_valid():
        context["error"] = " ".join(str(e) for e in form.non_field_errors())
        return render(request, "shop/account/password_reset_confirm.html", context)

    try:
        account = create_consumer_account(
            customer=order.customer,
            password=form.cleaned_data["new_password1"],
            tenant=tenant,
        )
    except ValueError as exc:
        return _invite_error(request, str(exc))

    log_activity(
        tenant=tenant,
        actor=account.user,
        action="consumer_account_created",
        target_type="customer_account",
        target_id=account.pk,
        target_label=order.customer.name or account.user.username,
        request=request,
    )
    login(request, account.user, backend="django.contrib.auth.backends.ModelBackend")
    enqueue_consumer_welcome(account)
    return redirect(consumer_welcome_redirect_url(order))


@ratelimit(key="ip", rate="30/m", block=True)  # type: ignore[untyped-decorator]
def shop_password_set(request: HttpRequest, uidb64: str, token: str) -> HttpResponse:
    """Wachtwoord instellen na reset-link. Na succes: inloggen en redirect."""
    try:
        uid = urlsafe_base64_decode(uidb64).decode()
        user = User.objects.get(pk=uid)
    except (ValueError, User.DoesNotExist, OverflowError):
        return render(
            request,
            "shop/account/password_reset_confirm.html",
            {"token_valid": False, "error": _("Ongeldige link.")},
            status=400,
        )

    if not default_token_generator.check_token(user, token):
        return render(
            request,
            "shop/account/password_reset_confirm.html",
            {"token_valid": False, "error": _("Ongeldige of verlopen link.")},
            status=400,
        )

    # Tenant-isolatie: user moet bij deze tenant horen
    account = getattr(user, "customeraccount", None)
    tenant = getattr(request, "tenant", None)
    if not account or account.tenant != tenant:
        return render(
            request,
            "shop/account/password_reset_confirm.html",
            {"token_valid": False, "error": _("Ongeldige link.")},
            status=400,
        )

    context: dict[str, Any] = {
        "token_valid": True,
        "form_action": reverse("shop-password-set", kwargs={"uidb64": uidb64, "token": token}),
    }

    if request.method == "POST":
        form = ShopPasswordSetForm(request.POST, tenant=tenant, user=user)
        if form.is_valid():
            user.set_password(form.cleaned_data["new_password1"])
            user.save(update_fields=["password"])
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            return redirect("/account/bestellingen/")
        context["error"] = " ".join(str(e) for e in form.non_field_errors())
        return render(request, "shop/account/password_reset_confirm.html", context)

    return render(request, "shop/account/password_reset_confirm.html", context)
