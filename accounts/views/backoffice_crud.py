"""Backoffice account CRUD-views: edit (redirect), toggle, password-link, password-set."""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import urlsafe_base64_decode
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from accounts.forms import ShopPasswordSetForm
from accounts.models import CustomerAccount
from accounts.services import send_password_link
from core.mixins import role_required
from core.models import TenantStaff
from core.services.staff_forgot_token import staff_forgot_token_generator


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def account_edit(request: HttpRequest, pk: int) -> HttpResponse:
    """301-redirect naar customer-detail `#account` anchor.

    Sinds COMMIT_7 leeft account-edit volledig op het klantprofiel. pk hier
    is `CustomerAccount.pk`; we doen een tenant-scoped lookup om het
    bijbehorende `customer_id` te vinden en redirecten daarnaartoe.
    Onbekende pk of cross-tenant → 404 (geen lek).
    """
    from django.http import HttpResponsePermanentRedirect
    from django.urls import reverse

    tenant = request.tenant  # type: ignore[attr-defined]
    account = get_object_or_404(CustomerAccount, pk=pk, tenant=tenant)
    # PLAN_KLANTPROFIEL_TABS COMMIT_5: Webshop-account-blok leeft op de
    # Instellingen-tab; querystring opent direct de juiste tab + anchor.
    target = reverse("customers:detail", args=[account.customer_id]) + "?tab=instellingen#account"
    return HttpResponsePermanentRedirect(target)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def account_send_password_link(request: HttpRequest, pk: int) -> HttpResponse:
    """Verstuur wachtwoord-instellen-link naar de klant.

    Sinds COMMIT_7 redirect naar klantprofiel ipv oude account-edit-pagina.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    account = get_object_or_404(CustomerAccount, pk=pk, tenant=tenant)
    email = account.user.email or account.customer.email
    send_password_link(account)
    messages.success(request, f"Wachtwoord-link verstuurd naar {email}")
    return redirect("customers:detail", customer_id=account.customer_id)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def account_toggle(request: HttpRequest, pk: int) -> HttpResponse:
    """Activeer of deactiveer een account.

    Sinds COMMIT_7 redirect naar het canonieke klantprofiel ipv de oude
    account-lijst. URL blijft beschikbaar voor backwards-compat van bookmarks/
    automatiseringen die mogelijk nog naar /klanten/accounts/<pk>/toggle/ POSTen.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    account = get_object_or_404(CustomerAccount, pk=pk, tenant=tenant)
    account.is_active = not account.is_active
    account.save(update_fields=["is_active", "updated_at"])
    status = "geactiveerd" if account.is_active else "gedeactiveerd"
    messages.success(request, f"Account {account.customer.name} {status}")
    return redirect("customers:detail", customer_id=account.customer_id)


def render_staff_password_set(
    request: HttpRequest,
    uidb64: str,
    token: str,
    *,
    template: str,
    success_url: str,
) -> HttpResponse:
    """Gedeelde set-wachtwoord-kern voor staff (backoffice + kassa-host).

    Verifieert uid + token (uitnodiging of vergeten-link) + actieve medewerker van
    deze tenant (fail-closed -> 400), toont en verwerkt de `ShopPasswordSetForm`
    (die `validate_password` aanroept), zet het wachtwoord, markeert de uitnodiging als geaccepteerd voor DEZE tenant, logt in
    en redirect naar ``success_url``. De host-specifieke views verschillen alleen
    in ``template`` + ``success_url``; de security-logica leeft hier, niet
    gedupliceerd. ``success_url`` is altijd een interne constante van de view (geen
    user-input), dus geen open-redirect-check nodig.
    """
    try:
        uid = urlsafe_base64_decode(uidb64).decode()
        user = User.objects.get(pk=uid)
    except (ValueError, User.DoesNotExist, OverflowError):
        return render(
            request, template, {"token_valid": False, "error": _("Ongeldige link.")}, status=400
        )

    # Twee soorten links: de uitnodiging (drie dagen) en "wachtwoord vergeten" (één
    # uur, eigen salt). Niet uitwisselbaar; welke het was verraadt de melding niet.
    if not (
        default_token_generator.check_token(user, token)
        or staff_forgot_token_generator.check_token(user, token)
    ):
        return render(
            request,
            template,
            {"token_valid": False, "error": _("Ongeldige of verlopen link.")},
            status=400,
        )

    # Fail-closed: alleen een actieve medewerker van DEZE bakkerij. Geen bakkerij bij
    # het adres, een gedeactiveerde medewerker of een inactieve gebruiker krijgt
    # dezelfde melding, zodat het antwoord niet verraadt waarom.
    tenant = getattr(request, "tenant", None)
    is_actieve_medewerker = (
        tenant is not None
        and TenantStaff.objects.for_tenant(tenant)
        .filter(user=user, is_active=True, user__is_active=True)
        .exists()
    )
    if not is_actieve_medewerker:
        return render(
            request, template, {"token_valid": False, "error": _("Ongeldige link.")}, status=400
        )

    context: dict[str, Any] = {"token_valid": True, "uidb64": uidb64, "token": token}

    if request.method == "POST":
        form = ShopPasswordSetForm(request.POST, tenant=tenant, user=user)
        if form.is_valid():
            user.set_password(form.cleaned_data["new_password1"])
            user.save(update_fields=["password"])

            # Mark TenantStaff as accepted - alleen voor DEZE tenant, niet alle
            # openstaande uitnodigingen van de user bij andere tenants.
            from django.utils import timezone

            TenantStaff.objects.filter(user=user, tenant=tenant, accepted_at__isnull=True).update(
                accepted_at=timezone.now()
            )

            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            return redirect(success_url)
        context["error"] = " ".join(str(e) for e in form.non_field_errors())
        return render(request, template, context)

    return render(request, template, context)


@ratelimit(key="ip", rate="30/m", block=True)  # type: ignore[untyped-decorator]
def backoffice_password_set(request: HttpRequest, uidb64: str, token: str) -> HttpResponse:
    """Wachtwoord instellen voor backoffice medewerkers na uitnodigingslink."""
    return render_staff_password_set(
        request, uidb64, token, template="auth/password_set.html", success_url="/"
    )
