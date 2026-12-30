"""Customer CRUD views: list page, create form, edit form."""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from accounts.models import CustomerAccount
from core.mixins import role_required
from core.models import TenantStaff
from core.services.activity_log import log_activity
from orders.services.bestelling_klantnaam import neem_klantnaam_over

from ..forms import CustomerCreateForm, CustomerEditForm
from ..models import Address, Customer
from ..services import find_customer_by_email, upsert_customer_address


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
def customer_list(request: HttpRequest) -> HttpResponse:
    """
    Customer list view — Alpine.js powered, data from API.
    """
    return render(request, "customers/customer_list.html")


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
def customer_create(request: HttpRequest) -> HttpResponse:
    """Create form for a new customer (GET/POST)."""
    from products.models import PriceCategory

    tenant = request.tenant  # type: ignore[attr-defined]
    errors: dict[str, str] = {}

    if request.method == "POST":
        form = CustomerCreateForm(request.POST, tenant=tenant)
        if form.is_valid():
            d = form.cleaned_data
            try:
                with transaction.atomic():
                    customer = Customer.objects.create(
                        name=d["name"],
                        email=d["email"],
                        phone=d["phone"],
                        note=d["note"],
                        company_name=d["company_name"],
                        vat_id=d["vat_id"],
                        kvk_number=d["kvk_number"],
                        tenant=tenant,
                    )
                    pc_id = d.get("price_category")
                    if pc_id is not None:
                        customer.price_category_id = pc_id
                        customer.save(update_fields=["price_category_id"])

                    # Save addresses
                    billing_data = {
                        "company": d["billing_company"],
                        "address_1": d["billing_address_1"],
                        "postcode": d["billing_postcode"],
                        "city": d["billing_city"],
                    }
                    upsert_customer_address(customer, Address.KIND_BILLING, billing_data)
                    if d["same_as_billing"]:
                        upsert_customer_address(customer, Address.KIND_SHIPPING, {})
                    else:
                        shipping_data = {
                            "address_1": d["shipping_address_1"],
                            "postcode": d["shipping_postcode"],
                            "city": d["shipping_city"],
                        }
                        upsert_customer_address(customer, Address.KIND_SHIPPING, shipping_data)

                    # Optionally create account
                    if d["create_account"]:
                        is_retail = (
                            customer.price_category and customer.price_category.slug == "retail"
                        )
                        try:
                            user = User.objects.create_user(username=d["email"], email=d["email"])
                            user.set_unusable_password()
                            user.save(update_fields=["password"])
                            CustomerAccount.objects.create(
                                user=user,
                                customer=customer,
                                tenant=tenant,
                                allows_on_account=d["allows_on_account"],
                                payment_term_days=d["payment_term_days"],
                                invoice_frequency="manual" if is_retail else "monthly",
                            )
                            messages.success(
                                request,
                                _(
                                    "Klant aangemaakt met account voor %(email)s. "
                                    "Verstuur de welkomstmail via het account-tabblad."
                                )
                                % {"email": d["email"]},
                            )
                        except IntegrityError:
                            messages.warning(
                                request,
                                _(
                                    "Klant aangemaakt, maar er bestaat al een gebruiker met dit e-mailadres."
                                ),
                            )
                    else:
                        messages.success(request, _("Klant aangemaakt"))
                log_activity(
                    tenant=tenant,
                    actor=request.user,
                    action="customer_created",
                    target_type="customer",
                    target_id=customer.id,
                    target_label=customer.display_name,
                    request=request,
                )
                # Nieuwe klant landt op het klantprofiel met de klantgegevens-card
                # direct in edit-mode (de losse edit-pagina is sinds COMMIT_5c vervangen).
                return redirect(
                    f"{reverse('customers:detail', args=[customer.pk])}"
                    "?tab=overzicht&edit=klantgegevens"
                )
            except IntegrityError:
                # Vangnet voor de race na clean_email: de unique constraint op
                # e-mail per tenant weigerde. Zelfde pad als de voordeur: melding
                # plus "Bedoel je deze klant?" in plaats van een 500.
                # Eerst opzoeken: add_error haalt "email" uit cleaned_data (= d).
                form.bestaande_klant = find_customer_by_email(tenant, d["email"])
                form.add_error("email", _("Er bestaat al een klant met dit e-mailadres."))
        # Invalide POST: bouw de ingevoerde waarden terug zodat het formulier ze
        # behoudt (de gedeelde veld-partial leest customer.* / addresses.*).
        errors = {field: str(form.errors[field][0]) for field in form.errors}
        bestaande = form.bestaande_klant
        bestaande_klant_ctx: dict[str, Any] | None = (
            {
                "id": bestaande.pk,
                "name": bestaande.name,
                "email": bestaande.email,
                "phone": bestaande.phone,
            }
            if bestaande is not None
            else None
        )
        repop: dict[str, Any] = {f: form[f].value() for f in form.fields}
        repop["price_category_id"] = repop.get("price_category")
        customer_ctx: dict[str, Any] | None = repop
        addresses_ctx: dict[str, Any] = {
            "billing": {
                "company": form["billing_company"].value(),
                "address_1": form["billing_address_1"].value(),
                "postcode": form["billing_postcode"].value(),
                "city": form["billing_city"].value(),
            },
            "shipping": (
                None
                if form["same_as_billing"].value()
                else {
                    "address_1": form["shipping_address_1"].value(),
                    "postcode": form["shipping_postcode"].value(),
                    "city": form["shipping_city"].value(),
                }
            ),
        }
    else:
        customer_ctx = None
        addresses_ctx = {}
        bestaande_klant_ctx = None

    price_categories = (
        PriceCategory.objects.for_tenant(tenant).filter(is_active=True).order_by("name")
    )

    context: dict[str, Any] = {
        "customer": customer_ctx,
        "addresses": addresses_ctx,
        "price_categories": price_categories,
        "errors": errors,
        "bestaande_klant": bestaande_klant_ctx,
    }
    return render(request, "customers/customer_create.html", context)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
def customer_edit(request: HttpRequest, customer_id: int) -> HttpResponse:
    """POST-handler voor de inline klantgegevens-card op het klantprofiel.

    De oude losse edit-pagina bestaat niet meer: een GET en een invalide POST
    redirecten allebei naar het profiel met de klantgegevens-card in edit-mode.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    customer = get_object_or_404(Customer.objects.for_tenant(tenant), pk=customer_id)
    profile_edit_url = (
        f"{reverse('customers:detail', args=[customer.pk])}?tab=overzicht&edit=klantgegevens"
    )

    if request.method != "POST":
        return redirect(profile_edit_url)

    form = CustomerEditForm(request.POST, tenant=tenant, customer_id=customer.pk)
    if not form.is_valid():
        # Lege naam / fout e-mailformaat worden client-side al afgevangen; dit
        # vangt de resterende server-side validatie af. Terug naar de card in
        # edit-mode met een foutmelding i.p.v. de oude pagina te renderen.
        if form.bestaande_klant is not None and list(form.errors) == ["email"]:
            # Het adres hoort al bij een andere klant: bied samenvoegen aan. Geen
            # foutmelding erbij, het bevestigscherm legt zelf uit wat er aan de hand is.
            return redirect(
                f"{reverse('customers:merge', args=[customer.pk])}?doel={form.bestaande_klant.pk}"
            )
        error_text = "; ".join(str(form.errors[field][0]) for field in form.errors)
        messages.error(request, _("Klantgegevens niet opgeslagen: %(fout)s") % {"fout": error_text})
        return redirect(profile_edit_url)

    d = form.cleaned_data
    old_email = customer.email
    oude_naam = customer.name
    customer.name = d["name"]
    customer.email = d["email"]
    customer.phone = d["phone"]
    customer.note = d["note"]
    customer.company_name = d["company_name"]
    customer.vat_id = d["vat_id"]
    customer.kvk_number = d["kvk_number"]
    pc_id = d.get("price_category")
    if pc_id is not None:
        customer.price_category_id = pc_id

    # Reset email_invalid flag when email address is changed
    if d["email"] != old_email and customer.email_invalid:
        customer.email_invalid = False
        customer.email_invalid_reason = ""
        customer.email_invalid_at = None
        # Reactiveer het oude adres bij de actieve mail-provider (suppression).
        from notifications.provider_suppression import remove_from_suppression_list

        remove_from_suppression_list(tenant, old_email)

    try:
        with transaction.atomic():
            customer.save()
    except IntegrityError:
        # Vangnet voor de race na clean_email: de unique constraint op e-mail
        # per tenant weigert; nette melding i.p.v. een 500.
        messages.error(
            request,
            _("Klantgegevens niet opgeslagen: er bestaat al een andere klant met dit e-mailadres."),
        )
        return redirect(profile_edit_url)

    # ── Upsert billing address ───────────────────────────
    billing_data = {
        "company": d["billing_company"],
        "address_1": d["billing_address_1"],
        "postcode": d["billing_postcode"],
        "city": d["billing_city"],
    }
    upsert_customer_address(customer, Address.KIND_BILLING, billing_data)

    # ── Upsert / delete shipping address ─────────────────
    if d["same_as_billing"]:
        upsert_customer_address(customer, Address.KIND_SHIPPING, {})
    else:
        shipping_data = {
            "address_1": d["shipping_address_1"],
            "postcode": d["shipping_postcode"],
            "city": d["shipping_city"],
        }
        upsert_customer_address(customer, Address.KIND_SHIPPING, shipping_data)

    # Bestellingen die nog de oude klantnaam dragen gaan mee (docs/features/bestelling-klantnaam.md).
    meegenomen = neem_klantnaam_over(
        customer=customer, oude_naam=oude_naam, actor=request.user, request=request
    )

    log_activity(
        tenant=request.tenant,  # type: ignore[attr-defined]
        actor=request.user,
        action="customer_edited",
        target_type="customer",
        target_id=customer.pk,
        target_label=customer.display_name,
        request=request,
    )
    if meegenomen:
        messages.success(
            request,
            ngettext(
                "Klantgegevens opgeslagen. De naam is ook op %(n)d bestelling aangepast.",
                "Klantgegevens opgeslagen. De naam is ook op %(n)d bestellingen aangepast.",
                meegenomen,
            )
            % {"n": meegenomen},
        )
    else:
        messages.success(request, _("Klantgegevens opgeslagen"))
    # next=detail (inline-edit op profiel) -> terug naar profiel; anders klassieke lijst.
    if d.get("next") == "detail":
        return redirect(
            f"{reverse('customers:detail', args=[customer.pk])}?tab=overzicht#klantgegevens"
        )
    return redirect("customers:list")
