"""Base form classes en settings forms voor MadeFlow multi-tenant views.

TenantForm      — voor niet-model forms met tenant context
TenantModelForm — voor ModelForms die automatisch tenant meekrijgen

Settings forms  — één Form class per SettingsView._handle_* method
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.utils.translation import gettext_lazy as _
from django.utils.translation import gettext_noop

from core.email_fields import StrictEmailField
from core.sanitize import sanitize_html
from core.services.oauth_state import consume_oauth_state_record

if TYPE_CHECKING:
    from core.models import Tenant


# ---------------------------------------------------------------------------
# Dutch decimal field (accepts comma as decimal separator)
# ---------------------------------------------------------------------------


class DutchDecimalField(forms.DecimalField):
    """DecimalField dat zowel '12.50' als '12,50' accepteert."""

    def to_python(self, value: Any) -> Any:
        if isinstance(value, str):
            value = value.replace(",", ".")
        return super().to_python(value)


# Hele getal: gewone cijfers, of groepen van drie met punten ("1.128", "12.345.678"). Een
# gegroepeerd getal begint nooit met een nul: "0.999" is dus 0,999 en geen 999.
_BEDRAG_GEGROEPEERD = r"[1-9]\d{0,2}(?:\.\d{3})+"
_BEDRAG_MET_KOMMA = re.compile(rf"(-?)(\d+|{_BEDRAG_GEGROEPEERD}),(\d+)")
_BEDRAG_DUIZENDTAL = re.compile(rf"-?{_BEDRAG_GEGROEPEERD}")
_BEDRAG_GEWOON = re.compile(r"-?\d+(?:\.\d+)?")


class BedragField(forms.DecimalField):
    """Geldbedrag dat punt en komma aanneemt; alleen voor geld, standaard twee decimalen.

    De regel:
    - Een komma is altijd de decimaal; punten ervoor zijn dan duizendtallen (groepen van drie).
    - Zonder komma is een punt gevolgd door precies drie cijfers een duizendtal; anders is de
      ene punt de decimaal.
    - Spaties en het euroteken aan de randen gaan eraf. Wat daarna niet eenduidig een bedrag is, wordt
      geweigerd met de gewone melding. Er wordt nooit afgerond of afgekapt: te veel decimalen
      is een fout.

    Voorbeelden:
        "50,00", "50.00", "50"  -> 50.00
        "1.128"                 -> 1128.00
        "1.128,55"              -> 1128.55
        "1.5", "1,5"            -> 1.50
        "12.345.678,90"         -> 12345678.90
        "1,128", "0.999"        -> drie decimalen: ongeldig bij twee
        "1.128.55", "12,34,56", "1.12,50", "1234.567", "abc" -> ongeldig

    Niet voor gewichten of percentages: daar leest `DutchDecimalField` "1.128" als 1,128.
    """

    def __init__(self, *, decimal_places: int | None = 2, **kwargs: Any) -> None:
        super().__init__(decimal_places=decimal_places, **kwargs)

    def to_python(self, value: Any) -> Any:
        if isinstance(value, str):
            value = self._naar_decimaaltekst(value)
        return super().to_python(value)

    def _naar_decimaaltekst(self, value: str) -> str:
        """Zet getypte tekst om naar tekst met een decimaalpunt; lege tekst blijft leeg."""
        tekst = value.strip().strip("€").strip()  # alleen aan de randen: "12 50" blijft ongeldig
        if not tekst:
            return ""
        met_komma = _BEDRAG_MET_KOMMA.fullmatch(tekst)
        if met_komma:
            teken, heel, decimalen = met_komma.groups()
            return f"{teken}{heel.replace('.', '')}.{decimalen}"
        if _BEDRAG_DUIZENDTAL.fullmatch(tekst):
            return tekst.replace(".", "")
        if _BEDRAG_GEWOON.fullmatch(tekst):
            return tekst
        raise ValidationError(self.error_messages["invalid"], code="invalid")


class TenantForm(forms.Form):
    """Base form met tenant context.

    Gebruik in views:
        form = BestelprocessForm(request.POST, tenant=request.tenant)
        if form.is_valid():
            data = form.cleaned_data
    """

    def __init__(self, *args: Any, tenant: Tenant | None = None, **kwargs: Any) -> None:
        self.tenant = tenant
        super().__init__(*args, **kwargs)


class TenantModelForm(forms.ModelForm):  # type: ignore[type-arg]
    """Base ModelForm met tenant context.

    Vult automatisch het tenant-veld bij save als het model een tenant FK heeft.

    Gebruik in views:
        form = CustomerForm(request.POST, tenant=request.tenant)
        if form.is_valid():
            customer = form.save()  # tenant wordt automatisch gezet
    """

    def __init__(self, *args: Any, tenant: Tenant | None = None, **kwargs: Any) -> None:
        self.tenant = tenant
        super().__init__(*args, **kwargs)

    def save(self, commit: bool = True) -> Any:
        instance = super().save(commit=False)
        if self.tenant and hasattr(instance, "tenant_id"):
            instance.tenant = self.tenant
        if commit:
            instance.save()
        return instance


# ═══════════════════════════════════════════════════════════════════════════
# Settings forms — one per SettingsView._handle_* method
# ═══════════════════════════════════════════════════════════════════════════


class BedrijfForm(TenantForm):
    name = forms.CharField(max_length=200)
    company_name = forms.CharField(max_length=200, required=False)
    company_address = forms.CharField(max_length=300, required=False)
    country = forms.RegexField(
        regex=r"^[A-Za-z]{2}\Z",
        required=False,
        strip=True,
        error_messages={"invalid": _("Vul een landcode van twee letters in.")},
    )
    google_place_id = forms.CharField(max_length=100, required=False)
    kvk_number = forms.CharField(max_length=20, required=False)
    btw_number = forms.CharField(max_length=30, required=False)
    iban = forms.CharField(max_length=40, required=False)
    notification_email = StrictEmailField(required=False)
    order_prefix = forms.CharField(
        max_length=5,
        validators=[
            RegexValidator(
                regex=r"^[A-Z0-9]{2,5}$",
                message=_(
                    "Bestelprefix: 2 tot 5 tekens, alleen hoofdletters en cijfers "
                    "(bijvoorbeeld TST of JOR)."
                ),
            ),
        ],
        help_text=(
            "Wijziging geldt alleen voor nieuwe bestellingen. "
            "Bestaande bestelnummers blijven ongewijzigd."
        ),
    )


class ReviewsVerversenForm(TenantForm):
    """Lege buitendeur voor de knop 'Recensies verversen'.

    Geen velden: de actie zelf is de invoer. Toch een form, zodat de knop
    dezelfde weg loopt als elke andere post (ADR-0002) en er geen
    request.POST-waarde rechtstreeks in de view belandt.
    """


class SanitizedCharField(forms.CharField):
    """CharField dat HTML sanitized via sanitize_html()."""

    def to_python(self, value: Any) -> str:
        result = super().to_python(value)
        if result:
            return str(sanitize_html(result))
        return str(result)


class JuridischForm(TenantForm):
    legal_terms_title = forms.CharField(max_length=100, initial="Algemene voorwaarden")
    legal_terms_content = SanitizedCharField(widget=forms.Textarea, required=False)
    legal_privacy_title = forms.CharField(max_length=100, initial="Privacyverklaring")
    legal_privacy_content = SanitizedCharField(widget=forms.Textarea, required=False)
    legal_cookies_title = forms.CharField(max_length=100, initial="Cookiebeleid")
    legal_cookies_content = SanitizedCharField(widget=forms.Textarea, required=False)


class FacturatieForm(TenantForm):
    """Velden van het Facturatie-instellingen-tab.

    Bevat naast de verzamelfacturatie-instellingen ook de schakelaar en het
    dagen-schema voor de automatische betalingsherinneringen. De schakelaar is
    een boolean in de UI; de view vertaalt hem naar het tijdstempel
    ``tenant.payment_reminders_enabled_at`` (leeg = uit), omdat dat moment
    tevens de grens is vanaf welke facturen automatisch herinnerd worden.
    """

    auto_send_invoices = forms.BooleanField(required=False)
    invoice_day_of_week = forms.IntegerField(min_value=0, max_value=6, required=False)
    invoice_prefix = forms.CharField(max_length=10, required=False)
    bank_account_name = forms.CharField(max_length=200, required=False)
    invoice_payment_terms_days = forms.IntegerField(min_value=1, max_value=365, required=False)
    payment_reminders_enabled = forms.BooleanField(required=False)
    reminder_1_days_after_due = forms.IntegerField(
        min_value=1,
        max_value=365,
        required=False,
        error_messages={
            "min_value": _("1e herinnering: kies 1 tot 365 dagen na de vervaldatum."),
            "max_value": _("1e herinnering: kies 1 tot 365 dagen na de vervaldatum."),
        },
    )
    reminder_2_days_after_r1 = forms.IntegerField(
        min_value=1,
        max_value=365,
        required=False,
        error_messages={
            "min_value": _("2e herinnering: kies 1 tot 365 dagen na de 1e herinnering."),
            "max_value": _("2e herinnering: kies 1 tot 365 dagen na de 1e herinnering."),
        },
    )
    dunning_days_after_r2 = forms.IntegerField(
        min_value=1,
        max_value=365,
        required=False,
        error_messages={
            "min_value": _("Aanmaning: kies 1 tot 365 dagen na de 2e herinnering."),
            "max_value": _("Aanmaning: kies 1 tot 365 dagen na de 2e herinnering."),
        },
    )

    def clean(self) -> dict[str, Any]:
        """Weiger een aangezette automaat zonder compleet dagen-schema.

        Zonder de drie dagen-velden zou de beslislaag op defaults terugvallen
        terwijl de gebruiker denkt iets anders ingesteld te hebben; ongeldige
        staat hoort aan de voordeur geweigerd te worden, niet stil hersteld.
        """
        cleaned = super().clean() or {}
        if not cleaned.get("payment_reminders_enabled"):
            return cleaned

        missing = [
            label
            for field, label in (
                ("reminder_1_days_after_due", str(_("1e herinnering"))),
                ("reminder_2_days_after_r1", str(_("2e herinnering"))),
                ("dunning_days_after_r2", str(_("aanmaning"))),
            )
            if cleaned.get(field) is None and field not in self.errors
        ]
        if missing:
            raise ValidationError(
                _("Vul het aantal dagen in voor: %(velden)s.") % {"velden": ", ".join(missing)}
            )
        return cleaned


class BoekhoudingForm(TenantForm):
    """Velden van het Boekhouding-instellingen-tab.

    Bevat (sinds COMMIT_2) ``accounting_export_format`` dat hiernaartoe verhuisde
    uit ``FacturatieForm``: het CSV-boekhoudpakket dat een tenant kiest. De keuze
    wordt op ``tenant.accounting_export_format`` opgeslagen en gelezen in het
    CSV-export-pad (``orders/views/reports_*``).
    """

    accounting_export_format = forms.ChoiceField(
        choices=[("", "Geen")]
        + [
            ("snelstart", "SnelStart"),
            ("exact", "Exact Online"),
            ("moneybird", "Moneybird"),
        ],
        required=False,
    )


class MedewerkerInviteForm(TenantForm):
    name = forms.CharField(max_length=200, required=False)
    email = StrictEmailField()
    role = forms.ChoiceField(choices=[])

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        from core.models import TenantStaff

        role_field = self.fields["role"]
        assert isinstance(role_field, forms.ChoiceField)
        role_field.choices = TenantStaff.ROLE_CHOICES


class MedewerkerRoleForm(TenantForm):
    staff_id = forms.IntegerField()
    role = forms.ChoiceField(choices=[])
    # Kassarechten van een kassamedewerker (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT).
    mag_derving = forms.BooleanField(required=False)
    mag_kastelling = forms.BooleanField(required=False)
    mag_dagrapport = forms.BooleanField(required=False)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        from core.models import TenantStaff

        role_field = self.fields["role"]
        assert isinstance(role_field, forms.ChoiceField)
        role_field.choices = TenantStaff.ROLE_CHOICES

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        staff_id = cleaned.get("staff_id")
        new_role = cleaned.get("role")
        if staff_id is None or new_role is None:
            return cleaned

        from core.models import TenantStaff

        # Onbekend/cross-tenant staff_id: de view handelt "Medewerker niet
        # gevonden" af, geen dubbele melding hier.
        staff = TenantStaff.objects.filter(pk=staff_id, tenant=self.tenant).first()
        if staff is None:
            return cleaned

        if staff.role == TenantStaff.ROLE_OWNER and new_role != TenantStaff.ROLE_OWNER:
            other_owners = (
                TenantStaff.objects.filter(
                    tenant=self.tenant,
                    role=TenantStaff.ROLE_OWNER,
                    is_active=True,
                )
                .exclude(pk=staff.pk)
                .count()
            )
            if other_owners == 0:
                raise ValidationError(
                    _(
                        "Je kunt de laatste eigenaar niet degraderen. "
                        "Wijs eerst een andere eigenaar aan."
                    )
                )
        return cleaned


class MedewerkerDeactivateForm(TenantForm):
    staff_id = forms.IntegerField()


class MedewerkerResendForm(TenantForm):
    staff_id = forms.IntegerField()

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        staff_id = cleaned.get("staff_id")
        if staff_id is None:
            return cleaned

        from core.models import TenantStaff

        staff = TenantStaff.objects.filter(pk=staff_id, tenant=self.tenant).first()
        if staff is None:
            raise ValidationError(_("Medewerker niet gevonden."))
        if not staff.is_active:
            raise ValidationError(
                _(
                    "Deze medewerker is gedeactiveerd. "
                    "Nodig hem opnieuw uit om weer toegang te geven."
                )
            )
        return cleaned


class MedewerkerPinResetForm(TenantForm):
    """Buitendeur voor het resetten van de pincode van een medewerker (eigenaar)."""

    staff_id = forms.IntegerField()

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        staff_id = cleaned.get("staff_id")
        if staff_id is None:
            return cleaned

        from core.models import TenantStaff

        staff = TenantStaff.objects.filter(pk=staff_id, tenant=self.tenant).first()
        if staff is None:
            raise ValidationError(_("Medewerker niet gevonden."))
        self.staff = staff
        return cleaned


class MedewerkerTotpResetForm(TenantForm):
    """Buitendeur voor het resetten van de 2FA van een medewerker (eigenaar)."""

    staff_id = forms.IntegerField()

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        staff_id = cleaned.get("staff_id")
        if staff_id is None:
            return cleaned

        from core.models import TenantStaff

        staff = TenantStaff.objects.filter(pk=staff_id, tenant=self.tenant).first()
        if staff is None:
            raise ValidationError(_("Medewerker niet gevonden."))
        from accounts.services.totp import (
            MULTI_TENANT_TOTP_RESET_ERROR,
            SUPERUSER_TOTP_RESET_ERROR,
            has_other_tenant_membership,
        )

        if staff.user.is_superuser:
            raise ValidationError(SUPERUSER_TOTP_RESET_ERROR)
        if has_other_tenant_membership(staff):
            raise ValidationError(MULTI_TENANT_TOTP_RESET_ERROR)
        self.staff = staff
        return cleaned


class SupportClickForm(TenantForm):
    """Form voor log_support_click: valideert de URL-path van de click.

    page_path wordt getruncated naar 500 chars in clean_page_path (contract
    vastgelegd in core.tests_support.test_log_support_click_truncates_long_path).
    max_length=2000 is een veiligheidsvangnet tegen extreem lange input.
    """

    page_path = forms.CharField(max_length=2000, required=False)

    def clean_page_path(self) -> str:
        raw = self.cleaned_data.get("page_path", "") or ""
        return raw[:500]


class SupportQuestionForm(TenantForm):
    """Form voor submit_support_question: de vraag uit de support-modal.

    Buitendeur van de twee-lagen-regel; het service-vangnet zit in
    core.services.support_service.send_support_question (weigert lege
    berichten van callers die deze form overslaan). page_path volgt het
    truncatie-contract van SupportClickForm.
    """

    message = forms.CharField(max_length=2000)
    page_path = forms.CharField(max_length=2000, required=False)

    def clean_message(self) -> str:
        return str(self.cleaned_data["message"]).strip()

    def clean_page_path(self) -> str:
        raw = self.cleaned_data.get("page_path", "") or ""
        return raw[:500]


class OAuthResultForm(TenantForm):
    """Valideert het statuskaartje van de OAuth-callback-redirect.

    De boekhoud-callback draait op ``madeflow.nl`` en kan zijn ``messages.*``
    daardoor niet cross-domain tonen (per-host sessie). Hij redirect met
    ``?koppeling=<provider>&status=<resultaat>`` naar het tenant-backoffice; de
    instellingen-router leest dit hier en toont de toast alsnog. Beide velden
    zijn ChoiceField's: een onbekende/ontbrekende waarde maakt de Form invalid
    (fail-closed -> geen toast), zodat ruwe query-input nooit wordt getoond.
    """

    koppeling = forms.ChoiceField(
        choices=[
            ("moneybird", "Moneybird"),
            ("exact", "Exact Online"),
            ("google", "Google"),
        ]
    )
    status = forms.ChoiceField(choices=[("gelukt", "gelukt"), ("mislukt", "mislukt")])


class GoogleOAuthCallbackForm(forms.Form):
    """Valideert de OAuth2-callback van de Google Business Profile-koppeling.

    Net als de boekhoud-``OAuthCallbackForm`` bewust geen ``TenantForm``: de
    callback draait op de vaste host ``madeflow.nl`` zonder ``request.tenant``.
    De tenant komt uit het eenmalige, kortlevende ``state``-nonce (gedeelde
    core-helper), niet uit de host of sessie. ``clean_state`` faalt fail-closed
    (ValidationError -> 400) bij een ontbrekend/verlopen/al-gebruikt nonce of een
    onbekende tenant-pk, en stasht de resolved ``tenant`` + ``provider``.
    """

    code = forms.CharField()
    state = forms.CharField()

    def clean_state(self) -> str:
        from core.models import Tenant

        state: str = self.cleaned_data["state"]
        record = consume_oauth_state_record(state)
        if record is None:
            raise ValidationError("Ongeldige state parameter.")
        try:
            tenant = Tenant.objects.get(pk=record.tenant_id)
        except Tenant.DoesNotExist:
            raise ValidationError("Onbekende bakkerij in state.") from None
        self.cleaned_data["tenant"] = tenant
        self.cleaned_data["provider"] = record.provider
        self.cleaned_data["record"] = record
        return state


class OAuthFinishForm(forms.Form):
    """De eenmalige overdrachtssleutel waarmee een koppeling op de tenant-host afrondt.

    Geen ``TenantForm``: de sleutel zelf zegt niets; ``claim_oauth_callback``
    toetst tenant en gebruiker (BakteamROOD okt 2026, B1).
    """

    k = forms.CharField(max_length=128)


class GoogleLocationMappingForm(TenantForm):
    """Per-locatie mapping van PickupLocation naar een Google-locatie.

    Bouwt dynamisch een ``loc_<pk>``-veld per afhaallocatie van de tenant. Elk
    veld is een ChoiceField met de gecachte Google-locatielijst (uit
    ``GoogleBusinessConfig.credentials["locations"]``) plus een lege "niet
    koppelen"-optie; een waarde buiten die lijst maakt de form invalid
    (fail-closed - een mapping-POST met een onbekende of andermans Google-locatie
    wordt niet opgeslagen). Een veld voor een PickupLocation van een andere tenant
    bestaat niet (queryset is tenant-gescoped), dus is niet adresseerbaar.
    """

    EMPTY_CHOICE = ("", gettext_noop("- Niet koppelen -"))

    def __init__(
        self,
        *args: Any,
        tenant: Tenant | None = None,
        google_locations: list[dict[str, str]] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, tenant=tenant, **kwargs)
        from orders.models import PickupLocation

        self._locations = (
            list(PickupLocation.objects.for_tenant(tenant).order_by("name"))
            if tenant is not None
            else []
        )
        choices = [(self.EMPTY_CHOICE[0], str(_(self.EMPTY_CHOICE[1])))] + [
            (loc.get("name", ""), loc.get("title") or loc.get("name", ""))
            for loc in (google_locations or [])
            if loc.get("name")
        ]
        for location in self._locations:
            self.fields[self.field_name(location.pk)] = forms.ChoiceField(
                choices=choices,
                required=False,
                initial=location.google_location_name,
                label=location.name,
                widget=forms.Select(attrs={"class": "form-select"}),
            )

    @staticmethod
    def field_name(pk: int) -> str:
        """Veldnaam voor een PickupLocation-pk."""
        return f"loc_{pk}"

    def location_fields(self) -> list[tuple[Any, Any]]:
        """(location, bound_field)-paren voor het template."""
        return [(loc, self[self.field_name(loc.pk)]) for loc in self._locations]

    def save(self) -> None:
        """Schrijf de gekozen google_location_name per locatie (alleen wijzigingen)."""
        for location in self._locations:
            value = self.cleaned_data.get(self.field_name(location.pk), "")
            if value != location.google_location_name:
                location.google_location_name = value
                location.save(update_fields=["google_location_name", "updated_at"])


class BeveiligingForm(TenantForm):
    """Buitendeur voor de Beveiliging-tab: 2FA-hoofdschakelaar + per-rol-plicht.

    Vaste velden voor de master en de twee instelbare rollen (baker/employee);
    cashier en owner zijn bewust geen veld, dus niet instelbaar. Het uitzetten van
    de master eist een expliciete bevestiging (``confirm_master_off``) zodat het
    geen ongelukje kan zijn; de service is de tweede laag (fail-closed).
    """

    totp_active = forms.BooleanField(required=False)
    baker_required = forms.BooleanField(required=False)
    employee_required = forms.BooleanField(required=False)
    confirm_master_off = forms.BooleanField(required=False)

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        if not cleaned.get("totp_active") and not cleaned.get("confirm_master_off"):
            raise ValidationError(
                _(
                    "Je zet tweestapsverificatie voor het hele team uit. "
                    "Bevestig dat je dat bewust doet; daarna is niemand beschermd, ook jij niet."
                )
            )
        return cleaned


class OAuthDoorstuurForm(forms.Form):
    """Alleen de ``state`` van een OAuth-callback, om de installatie te herkennen.

    Valideert niets van de state zelf: dat doet de callback-view van de installatie
    die hem uitgaf (PLAN_KLANTENLAAG_SCHEIDING, core/services/oauth_doorsturen.py).
    """

    state = forms.CharField(required=False, max_length=200, strip=False)
