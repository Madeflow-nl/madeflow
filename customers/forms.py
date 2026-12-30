"""Customer forms voor MadeFlow.

CustomerAccountCreateForm     - customer_account_create view
CustomerCreateForm            - customer_create view
CustomerEditForm              - customer_edit view
CustomerListFilterForm        - klantenlijst tab-filter
CustomerNoteForm              - update_note view (notities-textarea op klantprofiel)
CustomerMailPreferencesForm   - update_mail_preferences view (mailtoggles op klantkaart)
CustomerTabFilterForm         - klantprofiel tab-state (?tab= whitelist)
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from core.email_fields import StrictEmailField
from core.forms import TenantForm

if TYPE_CHECKING:
    from customers.models import Customer


class CustomerListFilterForm(TenantForm):
    """Filter-form voor de klantenlijst-API (`customer_list_api`).

    Velden: `tab` (whitelist), `alleen_afwijkend` (toon alleen klanten met een
    fulfilment-override) en `price_category` (filter op één klantgroep,
    tenant-scoped gevalideerd). De legacy querystring-parameters (search, sort,
    order, limit, offset) staan nog in de view zonder Form-conventie; een bredere
    migratie is buiten scope. Deze form voldoet aan CLAUDE.md "input via Form"
    voor de nieuwe velden.
    """

    ALLOWED_TABS = frozenset({"alle", "met-login", "op-rekening", "gearchiveerd"})
    tab = forms.CharField(required=False, max_length=20)
    alleen_afwijkend = forms.BooleanField(required=False)
    price_category = forms.IntegerField(required=False)

    def clean_tab(self) -> str:
        """Whitelist-check; onbekende of lege waarde valt stil terug op 'alle'."""
        raw = (self.cleaned_data.get("tab") or "").strip()
        return raw if raw in self.ALLOWED_TABS else "alle"

    def clean_price_category(self) -> int | None:
        """Tenant-scoped pk-check; `None` bij leeg, onbestaand of cross-tenant pk."""
        value = self.cleaned_data.get("price_category")
        if value is None or self.tenant is None:
            return None
        from products.models import PriceCategory

        if not PriceCategory.objects.for_tenant(self.tenant).filter(pk=value).exists():
            return None
        return int(value)


class CustomerTabFilterForm(TenantForm):
    """Tab-state filter voor het klantprofiel (`customer_detail`).

    Whitelist op `tab`; onbekende of lege waarde valt stil terug op "overzicht".
    Volgt het patroon van `CustomerListFilterForm` zodat de view alle tab-input
    via cleaned_data leest in plaats van rauwe querystring-toegang (ADR-0002).
    """

    ALLOWED_TABS = frozenset(
        {"overzicht", "instellingen", "bestellingen", "facturen", "mail", "tijdlijn"}
    )
    tab = forms.CharField(required=False, max_length=20)

    def clean_tab(self) -> str:
        raw = (self.cleaned_data.get("tab") or "").strip()
        return raw if raw in self.ALLOWED_TABS else "overzicht"


class CustomerNoteForm(TenantForm):
    """Mini-form voor de notities-textarea op customer_detail.

    max_length=10000 (~1.5x A4); voorkomt onbedoelde DB-bloat of misbruik via
    geplakte JSON-blobs. note is required=False zodat het veld leeg gemaakt
    kan worden.
    """

    note = forms.CharField(widget=forms.Textarea, required=False, max_length=10000)


class CustomerMailPreferencesForm(TenantForm):
    """Mini-form voor de twee Customer-mailtoggles op de klantkaart (autosave).

    Beide BooleanField required=False: een niet-aangevinkte checkbox komt niet in
    de POST mee en betekent dus False. De toggles leven op Customer (niet op
    CustomerAccount), dus dit form werkt ook voor een klant zonder webshop-account.
    """

    baking_reminder_enabled = forms.BooleanField(required=False)
    review_request_enabled = forms.BooleanField(required=False)


class CustomerAccountCreateForm(TenantForm):
    allows_on_account = forms.BooleanField(required=False)
    payment_term_days = forms.IntegerField(required=False, min_value=0)
    price_category = forms.IntegerField(required=False)

    def clean_payment_term_days(self) -> int:
        value = self.cleaned_data.get("payment_term_days")
        return value if value is not None else 30

    def clean_price_category(self) -> int | None:
        value = self.cleaned_data.get("price_category")
        if value is None or self.tenant is None:
            return None
        from products.models import PriceCategory

        if not PriceCategory.objects.for_tenant(self.tenant).filter(pk=value).exists():
            return None
        return int(value)


class CustomerCreateForm(TenantForm):
    """Form voor customer_create view.

    17 POST.get calls in de oude view vervangen. Custom error message
    op `name` behoudt het bestaande contract ("Naam is verplicht."). De
    cross-field check "create_account vereist email" zet de error op
    het `name` veld - dat is het bestaande (licht vreemde) gedrag dat
    hier 1-op-1 wordt gepreserveerd.
    """

    name = forms.CharField(
        max_length=200,
        error_messages={"required": gettext_lazy("Naam is verplicht.")},
    )
    email = StrictEmailField(max_length=255, required=False)
    phone = forms.CharField(max_length=50, required=False)
    note = forms.CharField(widget=forms.Textarea, required=False)
    company_name = forms.CharField(max_length=255, required=False)
    vat_id = forms.CharField(max_length=50, required=False)
    kvk_number = forms.CharField(max_length=20, required=False)
    price_category = forms.IntegerField(required=False)
    create_account = forms.BooleanField(required=False)
    same_as_billing = forms.BooleanField(required=False)
    billing_company = forms.CharField(max_length=255, required=False)
    billing_address_1 = forms.CharField(max_length=255, required=False)
    billing_postcode = forms.CharField(max_length=32, required=False)
    billing_city = forms.CharField(max_length=255, required=False)
    shipping_address_1 = forms.CharField(max_length=255, required=False)
    shipping_postcode = forms.CharField(max_length=32, required=False)
    shipping_city = forms.CharField(max_length=255, required=False)
    allows_on_account = forms.BooleanField(required=False)
    payment_term_days = forms.IntegerField(required=False, min_value=0)

    # Gevuld door clean_email als het adres al bij een klant hoort: de view
    # toont die als "Bedoel je deze klant?" in plaats van alleen een fout.
    bestaande_klant: Customer | None = None

    def clean_email(self) -> str:
        """Weiger aan de voordeur een e-mail die al bij een klant hoort.

        De database-constraint ``unique_customer_email_per_tenant`` is het
        fail-closed vangnet (de view vangt die IntegrityError voor de race).
        """
        # Lokale import: customers.services importeert customers.forms (cyclus).
        from .services import find_customer_by_email

        email = str(self.cleaned_data.get("email") or "").strip()
        if self.tenant is not None:
            self.bestaande_klant = find_customer_by_email(self.tenant, email)
        if self.bestaande_klant is not None:
            raise forms.ValidationError(_("Er bestaat al een klant met dit e-mailadres."))
        return email

    def clean_payment_term_days(self) -> int:
        value = self.cleaned_data.get("payment_term_days")
        return value if value is not None else 30

    def clean_price_category(self) -> int | None:
        value = self.cleaned_data.get("price_category")
        if value is None or self.tenant is None:
            return None
        from products.models import PriceCategory

        if not PriceCategory.objects.for_tenant(self.tenant).filter(pk=value).exists():
            return None
        return int(value)

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        # Een al afgewezen e-mail (bv. "bestaat al") ontbreekt in cleaned_data;
        # dan is hij wel ingevuld en klopt "verplicht" niet.
        if data.get("create_account") and not data.get("email") and "email" not in self.errors:
            raise ValidationError({"name": _("E-mailadres is verplicht voor account aanmaken.")})
        return data


class CustomerEditForm(TenantForm):
    """Form voor customer_edit view.

    16 POST.get calls in de oude view vervangen. Verschilt van
    CustomerCreateForm op 3 punten: geen create_account/allows_on_account/
    payment_term_days velden (edit raakt geen account), WEL een
    billing_company veld (alleen op edit-flow), en geen cross-field
    email-vereist-check (edit zet geen account op).

    Verbetering t.o.v. oude code: clean_price_category doet nu een
    tenant-scoped exists check. De oude view deed `int(price_category_id)`
    zonder check, wat een willekeurig integer accepteerde. Nieuwe gedrag:
    silent ignore (None) voor onbestaande of cross-tenant pk, consistent
    met CustomerCreateForm.
    """

    name = forms.CharField(
        max_length=200,
        error_messages={"required": gettext_lazy("Naam is verplicht.")},
    )
    email = StrictEmailField(max_length=255, required=False)
    phone = forms.CharField(max_length=50, required=False)
    note = forms.CharField(widget=forms.Textarea, required=False)
    company_name = forms.CharField(max_length=255, required=False)
    vat_id = forms.CharField(max_length=50, required=False)
    kvk_number = forms.CharField(max_length=20, required=False)
    price_category = forms.IntegerField(required=False)
    same_as_billing = forms.BooleanField(required=False)
    billing_company = forms.CharField(max_length=255, required=False)
    billing_address_1 = forms.CharField(max_length=255, required=False)
    billing_postcode = forms.CharField(max_length=32, required=False)
    billing_city = forms.CharField(max_length=255, required=False)
    shipping_address_1 = forms.CharField(max_length=255, required=False)
    shipping_postcode = forms.CharField(max_length=32, required=False)
    shipping_city = forms.CharField(max_length=255, required=False)
    # PLAN_KLANTPROFIEL_TABS COMMIT_5c: optioneel `next`-veld voor redirect-target
    # vanuit inline-edit op klantprofiel. Whitelist op "detail"; leeg of onbekend
    # valt terug op klassieke redirect naar klantenlijst.
    next = forms.CharField(required=False, max_length=10)

    # Gevuld door clean_email als het adres al bij een andere klant hoort: de view
    # biedt dan aan de twee klanten samen te voegen (docs/features/klanten-samenvoegen.md).
    bestaande_klant: Customer | None = None

    def __init__(self, *args: Any, customer_id: int | None = None, **kwargs: Any) -> None:
        self.customer_id = customer_id
        super().__init__(*args, **kwargs)

    def clean_email(self) -> str:
        """Weiger aan de voordeur een e-mail die al bij een andere klant hoort.

        De database-constraint ``unique_customer_email_per_tenant`` is het
        fail-closed vangnet (de view vangt die IntegrityError voor de race);
        deze check geeft de bakker een nette melding in plaats van een 500.
        """
        # Lokale import: customers.services importeert customers.forms (cyclus).
        from .services import find_customer_by_email

        email = str(self.cleaned_data.get("email") or "").strip()
        if self.tenant is not None:
            self.bestaande_klant = find_customer_by_email(
                self.tenant, email, exclude_customer_id=self.customer_id
            )
        if self.bestaande_klant is not None:
            raise forms.ValidationError(_("Er bestaat al een andere klant met dit e-mailadres."))
        return email

    def clean_price_category(self) -> int | None:
        value = self.cleaned_data.get("price_category")
        if value is None or self.tenant is None:
            return None
        from products.models import PriceCategory

        if not PriceCategory.objects.for_tenant(self.tenant).filter(pk=value).exists():
            return None
        return int(value)

    def clean_next(self) -> str:
        raw = (self.cleaned_data.get("next") or "").strip()
        return raw if raw == "detail" else ""
