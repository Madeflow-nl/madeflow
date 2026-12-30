"""Customer-account beheer: aanmaken, toggle, frequentie, fulfilment, mailings."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from accounts.forms import CustomerAccountSettingsForm, FacturatieModeForm
from accounts.models import CustomerAccount
from accounts.services.account_settings import (
    UnknownOverrideFieldError,
    save_account_setting,
    save_facturatie_mode,
)
from accounts.services.account_settings import (
    reset_account_setting as service_reset_account_setting,
)
from accounts.services.facturatie_mode import FacturatieMode
from accounts.services.overridable import ALLOWED_OVERRIDE_FIELDS
from core.mixins import role_required
from core.models import TenantStaff
from core.services.activity_log import log_activity

from ..forms import CustomerAccountCreateForm
from ..models import Customer


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def customer_account_create(request: HttpRequest, customer_id: int) -> HttpResponse:
    """Create a CustomerAccount for an existing customer."""
    tenant = request.tenant  # type: ignore[attr-defined]
    customer = get_object_or_404(Customer.objects.for_tenant(tenant), pk=customer_id)

    if not customer.email:
        messages.error(request, _("Klant heeft geen e-mailadres."))
        return redirect(_customer_detail_instellingen_account_url(customer_id))

    if CustomerAccount.objects.filter(customer=customer, tenant=tenant).exists():
        messages.error(request, _("Deze klant heeft al een account."))
        return redirect(_customer_detail_instellingen_account_url(customer_id))

    form = CustomerAccountCreateForm(request.POST, tenant=tenant)
    if not form.is_valid():
        messages.error(request, _("Ongeldige invoer."))
        return redirect(_customer_detail_instellingen_account_url(customer_id))

    d = form.cleaned_data

    # Prijscategorie bijwerken als meegegeven (clean doet tenant-scoped exists check)
    pc_id = d.get("price_category")
    if pc_id is not None:
        customer.price_category_id = pc_id
        customer.save(update_fields=["price_category_id"])

    try:
        with transaction.atomic():
            user = User.objects.create_user(username=customer.email, email=customer.email)
            user.set_unusable_password()
            user.save(update_fields=["password"])

            is_retail = customer.price_category and customer.price_category.slug == "retail"
            CustomerAccount.objects.create(
                user=user,
                customer=customer,
                tenant=tenant,
                allows_on_account=d["allows_on_account"],
                payment_term_days=d["payment_term_days"],
                invoice_frequency="manual" if is_retail else "monthly",
            )
    except IntegrityError:
        messages.error(request, _("Er bestaat al een gebruiker met dit e-mailadres."))
        return redirect(_customer_detail_instellingen_account_url(customer_id))

    messages.success(
        request,
        _("Account aangemaakt voor %(naam)s. Verstuur de welkomstmail via de knop hieronder.")
        % {"naam": customer.name},
    )
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="customer_account_created",
        target_type="customer",
        target_id=customer.id,
        target_label=customer.name,
        request=request,
    )
    return redirect(_customer_detail_instellingen_account_url(customer_id))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def customer_account_toggle(request: HttpRequest, customer_id: int) -> HttpResponse:
    """Toggle is_active on a customer's account."""
    tenant = request.tenant  # type: ignore[attr-defined]
    customer = get_object_or_404(Customer.objects.for_tenant(tenant), pk=customer_id)
    account = get_object_or_404(CustomerAccount, customer=customer, tenant=tenant)
    account.is_active = not account.is_active
    account.save(update_fields=["is_active", "updated_at"])
    if account.is_active:
        tekst = _("Account %(naam)s geactiveerd")
    else:
        tekst = _("Account %(naam)s gedeactiveerd")
    messages.success(request, tekst % {"naam": customer.name})
    log_activity(
        tenant=tenant,
        actor=request.user,
        action=(
            "customer_account_activated" if account.is_active else "customer_account_deactivated"
        ),
        target_type="customer",
        target_id=customer.id,
        target_label=customer.name,
        request=request,
    )
    return redirect(_customer_detail_instellingen_account_url(customer_id))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def update_note(request: HttpRequest, customer_id: int) -> HttpResponse:
    """Update Customer.note via CustomerNoteForm (textarea-blok op klantprofiel)."""
    from ..forms import CustomerNoteForm

    tenant = request.tenant  # type: ignore[attr-defined]
    customer = get_object_or_404(Customer.objects.for_tenant(tenant), pk=customer_id)

    form = CustomerNoteForm(request.POST, tenant=tenant)
    if not form.is_valid():
        messages.error(request, _("Notitie te lang of ongeldig."))
        return redirect(_customer_detail_overzicht_notities_url(customer_id))

    customer.note = form.cleaned_data["note"]
    customer.save(update_fields=["note", "updated_at"])
    messages.success(request, _("Notitie opgeslagen"))
    return redirect(_customer_detail_overzicht_notities_url(customer_id))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def update_account_setting(request: HttpRequest, customer_id: int, field_name: str) -> HttpResponse:
    """Update één override-veld op een CustomerAccount via dispatch-form.

    field_name komt uit de URL (geen POST.get), wordt expliciet gecheckt
    tegen `ALLOWED_OVERRIDE_FIELDS` (mass-assignment-bescherming) voordat de
    form wordt geinstantieerd.
    """
    if field_name not in ALLOWED_OVERRIDE_FIELDS:
        return HttpResponseBadRequest("Onbekend veld")

    tenant = request.tenant  # type: ignore[attr-defined]
    customer = get_object_or_404(Customer.objects.for_tenant(tenant), pk=customer_id)
    account = get_object_or_404(CustomerAccount, customer=customer, tenant=tenant)

    form = CustomerAccountSettingsForm(request.POST, field_name=field_name)
    if not form.is_valid():
        messages.error(request, _("Ongeldige waarde voor deze instelling."))
        return redirect(_customer_detail_instellingen_url(customer_id))

    try:
        save_account_setting(account, field_name, form.cleaned_data["value"])
    except UnknownOverrideFieldError:
        return HttpResponseBadRequest("Onbekend veld")
    except ValidationError as exc:
        # Cross-field business rule geweigerd (bv. auto-versturen zonder e-mailadres):
        # nette melding i.p.v. een 500. Buitendeur-fout, geen serverfout.
        messages.error(request, "; ".join(exc.messages))
        return redirect(_customer_detail_instellingen_url(customer_id))

    messages.success(request, _("Instelling opgeslagen"))
    return redirect(_customer_detail_instellingen_url(customer_id))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def update_facturatie_mode(request: HttpRequest, customer_id: int) -> HttpResponse:
    """Sla de facturatie-stand (Handmatig/Concept/Automatisch) op via de combi-modal.

    Eén POST zet stand + frequentie + volgende factuurdatum tegelijk. Validatie
    aan de buitendeur (FacturatieModeForm) plus fail-closed vangnet in de service
    (save_facturatie_mode). Nette melding bij ongeldige invoer, geen 500.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    customer = get_object_or_404(Customer.objects.for_tenant(tenant), pk=customer_id)
    account = get_object_or_404(CustomerAccount, customer=customer, tenant=tenant)

    form = FacturatieModeForm(request.POST, account=account)
    if not form.is_valid():
        msg = (
            "; ".join(str(e) for e in form.non_field_errors())
            or "Ongeldige invoer voor facturatie."
        )
        messages.error(request, msg)
        return redirect(_customer_detail_instellingen_url(customer_id))

    try:
        save_facturatie_mode(
            account,
            mode=FacturatieMode(form.cleaned_data["mode"]),
            frequency=form.cleaned_data.get("frequency") or "",
            next_date=form.cleaned_data.get("next_invoice_date"),
        )
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
        return redirect(_customer_detail_instellingen_url(customer_id))

    messages.success(request, _("Facturatie-instelling opgeslagen"))
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="customer_facturatie_mode_updated",
        target_type="customer",
        target_id=customer.id,
        target_label=customer.name,
        request=request,
    )
    return redirect(_customer_detail_instellingen_url(customer_id))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def reset_account_setting(request: HttpRequest, customer_id: int, field_name: str) -> HttpResponse:
    """Reset één override-veld terug naar de klantgroep-default."""
    if field_name not in ALLOWED_OVERRIDE_FIELDS:
        return HttpResponseBadRequest("Onbekend veld")

    tenant = request.tenant  # type: ignore[attr-defined]
    customer = get_object_or_404(Customer.objects.for_tenant(tenant), pk=customer_id)
    account = get_object_or_404(CustomerAccount, customer=customer, tenant=tenant)

    try:
        service_reset_account_setting(account, field_name)
    except UnknownOverrideFieldError:
        return HttpResponseBadRequest("Onbekend veld")

    messages.success(request, _("Instelling teruggezet"))
    return redirect(_customer_detail_instellingen_url(customer_id))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def update_mail_preferences(request: HttpRequest, customer_id: int) -> HttpResponse:
    """Zet de twee Customer-mailtoggles op de klantkaart (telefonische afmelding = 1 handeling).

    Werkt ook zonder webshop-account: de toggles leven op Customer.
    """
    from accounts.services.email_preferences import set_customer_mail_toggles

    from ..forms import CustomerMailPreferencesForm

    tenant = request.tenant  # type: ignore[attr-defined]
    customer = get_object_or_404(Customer.objects.for_tenant(tenant), pk=customer_id)

    form = CustomerMailPreferencesForm(request.POST, tenant=tenant)
    if not form.is_valid():
        messages.error(request, _("Ongeldige waarde voor de e-mailvoorkeuren."))
        return redirect(_customer_detail_instellingen_url(customer_id))

    set_customer_mail_toggles(
        customer,
        baking_reminder_enabled=form.cleaned_data["baking_reminder_enabled"],
        review_request_enabled=form.cleaned_data["review_request_enabled"],
    )
    messages.success(request, _("E-mailvoorkeuren opgeslagen"))
    return redirect(_customer_detail_instellingen_url(customer_id))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def customer_account_send_password_reset(request: HttpRequest, customer_id: int) -> HttpResponse:
    """Stuur wachtwoord-reset mail naar klant met actief account."""
    from accounts.services import send_password_link

    tenant = request.tenant  # type: ignore[attr-defined]
    customer = get_object_or_404(Customer.objects.for_tenant(tenant), pk=customer_id)

    try:
        account = CustomerAccount.objects.get(customer=customer, tenant=tenant)
    except CustomerAccount.DoesNotExist:
        messages.error(request, _("Deze klant heeft geen account."))
        return redirect(_customer_detail_instellingen_account_url(customer_id))

    if not account.is_active:
        messages.error(request, _("Account is niet actief."))
        return redirect(_customer_detail_instellingen_account_url(customer_id))

    send_password_link(account, subject=f"Wachtwoord opnieuw instellen - {tenant.name}")
    email = account.user.email or customer.email
    messages.success(
        request, _("Wachtwoord-reset mail verstuurd naar %(email)s") % {"email": email}
    )
    return redirect(_customer_detail_instellingen_account_url(customer_id))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def customer_account_send_welcome(request: HttpRequest, customer_id: int) -> HttpResponse:
    """Verstuur welkomstmail met wachtwoord-instel link naar klant."""
    from accounts.services import send_account_welcome_email

    tenant = request.tenant  # type: ignore[attr-defined]
    customer = get_object_or_404(Customer.objects.for_tenant(tenant), pk=customer_id)

    try:
        account = CustomerAccount.objects.get(customer=customer, tenant=tenant)
    except CustomerAccount.DoesNotExist:
        messages.error(request, _("Deze klant heeft geen account."))
        return redirect(_customer_detail_instellingen_account_url(customer_id))

    if not account.is_active:
        messages.error(request, _("Account is niet actief."))
        return redirect(_customer_detail_instellingen_account_url(customer_id))

    send_account_welcome_email(account)
    email = account.user.email or customer.email
    messages.success(request, _("Welkomstmail verstuurd naar %(email)s") % {"email": email})
    return redirect(_customer_detail_instellingen_account_url(customer_id))


def _customer_detail_url(customer_id: int) -> str:
    """Return the detail (klantprofiel) URL for a customer."""
    from django.urls import reverse

    return reverse("customers:detail", args=[customer_id])


def _customer_detail_instellingen_account_url(customer_id: int) -> str:
    """Klantprofiel met Instellingen-tab geopend + scroll naar #account-anchor.

    PLAN_KLANTPROFIEL_TABS COMMIT_5: het Webshop-account-blok leeft op de
    Instellingen-tab; querystring opent direct de juiste tab + anchor.
    """
    return f"{_customer_detail_url(customer_id)}?tab=instellingen#account"


def _customer_detail_instellingen_url(customer_id: int) -> str:
    """Klantprofiel met Instellingen-tab geopend + scroll naar #instellingen-anchor."""
    return f"{_customer_detail_url(customer_id)}?tab=instellingen#instellingen"


def _customer_detail_overzicht_notities_url(customer_id: int) -> str:
    """Klantprofiel met Overzicht-tab geopend + scroll naar #notities-anchor."""
    return f"{_customer_detail_url(customer_id)}?tab=overzicht#notities"
