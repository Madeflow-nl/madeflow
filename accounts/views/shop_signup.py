"""Webshop-views voor het aanmaken van een account zonder bestelling.

Twee pagina's: de aanvraag (`/account/aanmaken/`, mailt hoogstens een
activatielink en antwoordt altijd hetzelfde) en het activeren
(`/account/activeren/<token>/`, de enige plek waar het account ontstaat).

De business rules staan in `accounts/services/consumer_signup.py`; deze module
doet alleen HTTP: binding, rendering en redirect. Zie
`docs/features/account-aanmaken.md`.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, pgettext
from django_ratelimit.decorators import ratelimit

from accounts.forms import SignupActivateForm, SignupRequestForm
from accounts.services.consumer_signup import (
    activate_signup,
    load_signup_context,
    send_signup_link,
    signup_welcome_redirect_url,
)
from accounts.services.welkom_teksten import maandbericht_tekst, welkom_teksten
from api.turnstile import verify_turnstile
from core.services.activity_log import log_activity

REQUEST_ERROR = gettext_lazy("Controleer je e-mailadres en probeer het opnieuw.")


def _activate_error(request: HttpRequest, error: str) -> HttpResponse:
    """Foutstaat van de activeerpagina (ongeldig, verlopen of al gebruikt)."""
    return render(
        request,
        "shop/account/password_reset_confirm.html",
        {
            "token_valid": False,
            "error": error,
            "error_hint": _(
                "Vraag hieronder een nieuwe link aan, of log in als je al een account hebt."
            ),
            "retry_url": reverse("shop-signup"),
        },
        status=400,
    )


@ratelimit(key="ip", rate="5/h", method="POST", block=True)  # type: ignore[untyped-decorator]
def shop_signup_request(request: HttpRequest) -> HttpResponse:
    """Aanmeldpagina: vraag een activatielink aan op een e-mailadres.

    Antwoordt altijd hetzelfde, of het adres nu bekend is of niet
    (anti-enumeratie). Bestaat voor elke webshop, los van de inloglink-schakelaar.
    """
    tenant = getattr(request, "tenant", None)
    context: dict[str, Any] = {}

    if request.method != "POST":
        return render(request, "shop/account/signup.html", context)

    form = SignupRequestForm(request.POST, tenant=tenant)
    if not form.is_valid() or tenant is None:
        context["error"] = REQUEST_ERROR
        return render(request, "shop/account/signup.html", context)

    if not verify_turnstile(form.cleaned_data["turnstile_token"]):
        context["error"] = REQUEST_ERROR
        return render(request, "shop/account/signup.html", context, status=403)

    email = form.cleaned_data["email"]
    send_signup_link(tenant, email, request=request, language=request.LANGUAGE_CODE)

    context["sent"] = True
    context["email"] = email
    return render(request, "shop/account/signup.html", context)


@ratelimit(key="ip", rate="30/m", block=True)  # type: ignore[untyped-decorator]
def shop_signup_activate(request: HttpRequest, token: str) -> HttpResponse:
    """Account activeren via de link uit de aanmeldmail.

    Dit is de enige plek waar een account zonder bestelling ontstaat: alleen wie
    de mailbox opent heeft een geldig token. Fail-closed op handtekening, TTL,
    scope, tenant en op een al bestaand account.
    """
    from branding.models import BrandKit

    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return _activate_error(request, _("Ongeldige link."))

    signup = load_signup_context(token, tenant)
    if signup is None:
        return _activate_error(request, _("Ongeldige of verlopen link."))
    email = signup.email

    context: dict[str, Any] = {
        "token_valid": True,
        "auth_title": _("Vul hier je gegevens in"),
        "form_action": reverse("shop-signup-activate", kwargs={"token": token}),
        "signup_names": True,
        "signup_email": email,
        # De maandbericht-keuze hoort bij het welkomstscherm-pakket; de zin stelt
        # de bakkerij in (BrandKit.maandbericht_tekst).
        "signup_monthly_update": tenant.welcome_screen_enabled,
        "maandbericht_tekst": (
            maandbericht_tekst(BrandKit.load(tenant)) if tenant.welcome_screen_enabled else ""
        ),
        "submit_label": _("Account aanmaken"),
    }

    if request.method != "POST":
        return render(request, "shop/account/password_reset_confirm.html", context)

    form = SignupActivateForm(request.POST, tenant=tenant)
    if not form.is_valid():
        context["error"] = " ".join(
            str(message) for messages in form.errors.values() for message in messages
        )
        # Wat wel valideerde blijft staan: een klant die op een te zwak wachtwoord
        # strandt hoeft zijn naam niet opnieuw te typen.
        context["signup_first_name"] = form.cleaned_data.get("first_name", "")
        context["signup_last_name"] = form.cleaned_data.get("last_name", "")
        context["signup_phone"] = form.cleaned_data.get("phone", "")
        return render(request, "shop/account/password_reset_confirm.html", context)

    try:
        account = activate_signup(
            tenant=tenant,
            email=email,
            first_name=form.cleaned_data["first_name"],
            last_name=form.cleaned_data["last_name"],
            password=form.cleaned_data["new_password1"],
            phone=form.cleaned_data["phone"],
            monthly_update=form.cleaned_data["monthly_update"],
            request=request,
            language=signup.language,
        )
    except ValueError as exc:
        return _activate_error(request, str(exc))

    login(request, account.user, backend="django.contrib.auth.backends.ModelBackend")
    if tenant.welcome_screen_enabled:
        return redirect("shop-welcome")
    return redirect(signup_welcome_redirect_url())


@login_required(login_url="/account/login/")
def shop_welcome(request: HttpRequest) -> HttpResponse:
    """Welkomstscherm na het aanmaken van een account.

    Vervangt de welkomstmail voor wie zich zonder bestelling aanmeldt: de bakker
    stelt zich voor, de bestelherinnering staat er direct op, en de klant leest
    wat het account kan. De teksten stelt de bakkerij in (`welkom_teksten`); de
    pagina bestaat alleen waar `Tenant.welcome_screen_enabled` aan staat (404 zoals
    de inloglink dat doet).
    """
    from accounts.forms import WelcomeReminderForm
    from accounts.utils import get_customer_account
    from branding.models import BrandKit
    from recurring_orders.services.mandate import direct_debit_refusal_reason

    tenant = getattr(request, "tenant", None)
    if tenant is None or not tenant.welcome_screen_enabled:
        raise Http404("Welkomstscherm staat niet aan voor deze webshop.")

    account = get_customer_account(request)
    if account is None or account.tenant_id != tenant.pk:
        raise Http404("Geen klantaccount voor deze webshop.")

    gekozen_dag: int | None = account.reminder_days[0] if account.reminder_days else None
    if request.method == "POST":
        form = WelcomeReminderForm(request.POST, tenant=tenant)
        if form.is_valid():
            gekozen_dag = form.cleaned_data["weekday"]
            account.reminder_days = [gekozen_dag]
            account.save(update_fields=["reminder_days"])
            log_activity(
                tenant=tenant,
                actor=account.user,
                action="bestelherinnering_ingesteld",
                target_type="customeraccount",
                target_id=account.pk,
                target_label=account.customer.name or account.user.username,
                request=request,
            )
        return redirect("shop-welcome")

    brandkit = BrandKit.load(tenant)

    # De vaste bestelling alleen noemen als de klant hem echt kan starten;
    # anders belooft de tekst een vinkje dat er niet is.
    toont_vaste_bestelling = direct_debit_refusal_reason(tenant, account.customer) is None

    return render(
        request,
        "shop/account/welkom.html",
        {
            "voornaam": account.user.first_name or "",
            "portret": brandkit.welcome_image or brandkit.about_image,
            "gekozen_dag": gekozen_dag,
            "suggested_day": (timezone.localtime(timezone.now()).weekday() - 2) % 7,
            "day_labels": [
                pgettext("weekdag kort", "Ma"),
                pgettext("weekdag kort", "Di"),
                pgettext("weekdag kort", "Wo"),
                pgettext("weekdag kort", "Do"),
                pgettext("weekdag kort", "Vr"),
                pgettext("weekdag kort", "Za"),
                pgettext("weekdag kort", "Zo"),
            ],
            "toont_vaste_bestelling": toont_vaste_bestelling,
            **welkom_teksten(tenant, brandkit),
        },
    )
