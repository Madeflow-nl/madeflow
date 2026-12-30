"""
Forms for onboarding wizard steps.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from django import forms
from django.core.exceptions import ValidationError

from branding.models import BrandKit
from core.email_fields import StrictEmailField
from core.forms import TenantForm
from core.models import Tenant
from core.models.tenant import validate_domain_hostname
from core.validators import validate_uploaded_image
from orders.models import PickupLocation

# Zelfde bestelprefix-regel als de backoffice (BedrijfForm.order_prefix): 2-5
# hoofdletters/cijfers. Houdt een prefix die in onboarding gezet wordt geldig
# voor de backoffice-editor (geen inconsistente invoer).
_ORDER_PREFIX_RE = re.compile(r"^[A-Z0-9]{2,5}$")

# Mollie API-key vorm: ``live_``/``test_`` gevolgd door alfanumerieke tekens
# (in de praktijk 30). Bewust soepel (>=20): dit is alleen de buitendeur-
# vormcheck zodat overduidelijke onzin meteen 400 geeft; of de key ECHT werkt
# bepaalt de live test-call (``verify_mollie_api_key``) in de view.


class BrandingForm(forms.ModelForm[BrandKit]):
    """Form for the branding wizard step.

    Validates text fields only: color_accent, font_preset, tagline.
    Logo and hero_image are handled separately in the view (same pattern
    as SettingsView._handle_uitstraling) — file processing and validation
    happen inside BrandKit.save().
    """

    class Meta:
        model = BrandKit
        fields = ["color_accent", "font_preset", "tagline"]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["tagline"].required = False
        self.fields["font_preset"].required = False


class BusinessForm(forms.ModelForm[Tenant]):
    """Form for the business details wizard step."""

    class Meta:
        model = Tenant
        fields = [
            "company_name",
            "company_address",
            "company_postcode",
            "company_city",
            "company_phone",
            "notification_email",
            "kvk_number",
            "btw_number",
            "iban",
            "order_prefix",
        ]
        field_classes = {"notification_email": StrictEmailField}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        required = [
            "company_name",
            "company_address",
            "company_postcode",
            "company_city",
            "company_phone",
            "notification_email",
        ]
        for field_name in required:
            self.fields[field_name].required = True

        self.fields["order_prefix"].required = False
        self.fields["company_name"].help_text = "De officiële naam van je bakkerij"
        self.fields["notification_email"].help_text = "Hier ontvang je bestellingen en notificaties"
        self.fields["kvk_number"].help_text = "Niet verplicht, maar wel nodig voor facturen"
        self.fields["btw_number"].help_text = "Bijv. NL123456789B01"
        self.fields["iban"].help_text = "Voor op je facturen"
        self.fields["order_prefix"].help_text = (
            "Begin van je bestelnummers, bijv. KEK-0001 (max 5 tekens)"
        )

    def clean_order_prefix(self) -> str:
        # Lege prefix → terug naar de zinvolle default i.p.v. een leeg ordernummer.
        value: str = (self.cleaned_data.get("order_prefix") or "").strip().upper() or "BLU"
        if not _ORDER_PREFIX_RE.match(value):
            raise ValidationError("Bestelprefix: 2 tot 5 letters of cijfers, bijv. KEK.")
        return value


class OrderSettingsForm(forms.Form):
    """Form for the order settings wizard step."""

    cutoff_time = forms.TimeField(
        required=True,
        initial="20:00",
        widget=forms.TimeInput(attrs={"type": "time"}),
        help_text="",
    )
    minimum_order_amount = forms.DecimalField(
        required=False,
        initial=Decimal("0.00"),
        min_value=Decimal("0.00"),
        help_text="0 = geen minimum",
    )
    shipping_fee = forms.DecimalField(
        required=False,
        initial=Decimal("0.00"),
        min_value=Decimal("0.00"),
        help_text="0 = geen verzending / gratis",
    )
    free_shipping_threshold = forms.DecimalField(
        required=False,
        min_value=Decimal("0.00"),
        help_text="Gratis verzending boven dit bedrag (leeg = niet actief)",
    )
    order_cutoff_days = forms.IntegerField(
        required=False,
        initial=1,
        min_value=0,
        max_value=7,
        help_text="",
    )
    production_lead_days = forms.IntegerField(
        required=False,
        initial=0,
        min_value=0,
        max_value=7,
        help_text="Hoeveel dagen voor de afhaaldag begin je met bakken? 0 = op de dag zelf",
    )
    order_expiry_days = forms.IntegerField(
        required=False,
        initial=3,
        min_value=1,
        max_value=30,
        help_text="Onbetaalde bestellingen worden na dit aantal dagen automatisch geannuleerd",
    )


class LocationForm(forms.ModelForm[PickupLocation]):
    """Form for the locations wizard step.

    allows_cod is een extra veld (niet in Meta/model): bepaalt of
    contante betaling bij afhalen is toegestaan op deze locatie.
    Wordt in de view vertaald naar excluded_payment_methods.
    """

    allows_cod = forms.BooleanField(required=False)

    class Meta:
        model = PickupLocation
        fields = ["name", "address", "type", "phone", "image"]
        widgets = {
            "address": forms.TextInput(
                attrs={
                    "placeholder": "Begin te typen voor suggesties...",
                    "autocomplete": "off",
                }
            ),
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["name"].required = True
        self.fields["name"].widget.attrs["placeholder"] = "Bijv. Bakkerij De Volle Halm"
        self.fields["name"].widget.attrs["autocomplete"] = "off"
        self.fields["address"].required = True
        self.fields["phone"].required = False
        self.fields["type"].initial = "shop"
        self.fields["image"].required = False
        self.fields["image"].help_text = "Optioneel - zonder foto tonen we een kaartje"


class ProductCreateForm(TenantForm):
    """Form voor onboarding product_create AJAX endpoint.

    Dekt de statische velden plus de foto. De dynamische price_{cat_id} loop
    blijft in de view (DB-PK-gebaseerde veldnamen, gedocumenteerde
    uitzondering). De foto gaat door ``validate_uploaded_image`` (geen SVG,
    geen HTML onder ons domein; BakteamROOD okt 2026, BTR-2026-0028).
    """

    name = forms.CharField(
        max_length=200,
        error_messages={"required": "Naam is verplicht"},
    )
    category = forms.CharField(max_length=200, required=False)
    short_description = forms.CharField(required=False, max_length=160)
    weight_display = forms.CharField(max_length=50, required=False)
    vat_category_id = forms.IntegerField(required=False)
    image = forms.ImageField(required=False, validators=[validate_uploaded_image])

    def clean_vat_category_id(self) -> int | None:
        value = self.cleaned_data.get("vat_category_id")
        if value is None or self.tenant is None:
            return None
        from products.models import VatCategory

        if not VatCategory.objects.filter(pk=value, tenant=self.tenant).exists():
            return None
        return int(value)


class OnboardingReviewsForm(TenantForm):
    google_place_id = forms.CharField(max_length=100, required=False)


class DomainForm(forms.Form):
    """Form voor de Domein-stap: keuze van het webshop-adres + (bij een eigen
    domein) de hostname.

    Buitendeur (ADR-0002): hostname-validatie via ``validate_domain_hostname``
    (puur string, géén netwerk-call → geen SSRF). Zet **nooit** ``domain_verified``
    — dat is de admin/rood-activatie. Keuze ``staging`` heeft geen domein nodig.
    """

    CHOICE_SUBDOMAIN = "subdomain"
    CHOICE_STAGING = "staging"
    CHOICE_FULL = "full"
    CHOICES = [
        (CHOICE_SUBDOMAIN, "Ja, ik heb al een website"),
        (CHOICE_FULL, "Nee, regel mijn domein volledig"),
        (CHOICE_STAGING, "Ik wil eerst gewoon starten"),
    ]

    domain_choice = forms.ChoiceField(choices=CHOICES)
    domain = forms.CharField(required=False, max_length=255)

    def __init__(self, *args: Any, tenant: Tenant | None = None, **kwargs: Any) -> None:
        self.tenant = tenant
        super().__init__(*args, **kwargs)

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        choice = cleaned.get("domain_choice")
        domain = (cleaned.get("domain") or "").strip().lower()
        if choice in (self.CHOICE_SUBDOMAIN, self.CHOICE_FULL):
            if not domain:
                raise ValidationError({"domain": "Vul je eigen domein in."})
            try:
                validate_domain_hostname(domain)
            except ValidationError as exc:
                raise ValidationError({"domain": exc.messages}) from exc
            if self.tenant is not None:
                from onboarding.domain_service import validate_domain_choice

                mode = Tenant.HOSTING_FULL if choice == self.CHOICE_FULL else Tenant.HOSTING_MODULE
                validate_domain_choice(self.tenant, domain, mode)
            cleaned["domain"] = domain
        else:
            cleaned["domain"] = ""
        return cleaned
