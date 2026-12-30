from __future__ import annotations

import copy
import re
from typing import TYPE_CHECKING, Any

from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from accounts.services.email_preferences import SOORT_LABELS
from accounts.services.facturatie_mode import FacturatieMode, validate_facturatie_state
from accounts.services.overridable import INVOICE_FREQUENCY_CHOICES_LIST, OVERRIDABLE_FIELDS
from accounts.services.profiel import find_active_staff_by_voornaam
from core.email_fields import StrictEmailField
from core.forms import TenantForm

if TYPE_CHECKING:
    from accounts.models import CustomerAccount


class CustomerAccountSettingsForm(forms.Form):
    """Dispatch-form: validatie per veld uit `OVERRIDABLE_FIELDS` registry.

    Constructor neemt `field_name` als routing-parameter; het bijbehorende
    `FieldSpec` levert het juiste form-field op (met choices, widget, validators).
    Single field `value` dat namens het registry-veld wordt gecheckt.

    Geen cross-field check in COMMIT_4 (registry bevat nog geen velden met
    onderlinge afhankelijkheid). Hook in `clean()` blijft voor COMMIT_5 als
    auto_send_invoice + allows_on_account aan de registry worden toegevoegd.
    """

    def __init__(self, *args: Any, field_name: str, **kwargs: Any) -> None:
        if field_name not in OVERRIDABLE_FIELDS:
            raise KeyError(
                f"Onbekend override-veld: {field_name!r}. Bekend: {sorted(OVERRIDABLE_FIELDS)}"
            )
        super().__init__(*args, **kwargs)
        spec = OVERRIDABLE_FIELDS[field_name]
        # Kloon de field-instance zodat we de registry-instance niet muteren
        # via form-state (Django mutates bound-data op `form.fields[X]`).
        cloned = copy.deepcopy(spec.form_field)
        cloned.label = _(spec.label)
        self.fields["value"] = cloned
        self._field_name = field_name

    @property
    def field_name(self) -> str:
        return self._field_name


class FacturatieModeForm(forms.Form):
    """Buitendeur voor de 3-standen facturatie-modal (stand + frequentie + datum).

    Slaat drie velden in één keer op via ``save_facturatie_mode``. ``clean()``
    leunt op ``validate_facturatie_state`` zodat de cross-field-regels
    (frequentie/datum verplicht bij Concept/Automatisch; op-rekening + e-mail
    bij Automatisch) aan de buitendeur een nette fout geven; de service blijft
    het fail-closed vangnet.
    """

    mode = forms.ChoiceField(
        choices=[
            (FacturatieMode.HAND.value, "Handmatig"),
            (FacturatieMode.CONCEPT.value, "Concept klaarzetten"),
            (FacturatieMode.AUTO.value, "Automatisch versturen"),
        ]
    )
    frequency = forms.ChoiceField(
        choices=[c for c in INVOICE_FREQUENCY_CHOICES_LIST if c[0] != "manual"],
        required=False,
    )
    next_invoice_date = forms.DateField(required=False)

    def __init__(self, *args: Any, account: CustomerAccount, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._account = account

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        mode = data.get("mode")
        if not mode:
            return data  # ChoiceField gaf al een veld-fout
        account = self._account
        has_email = bool((account.customer.email or "").strip())
        # Cross-field via de gedeelde state-validator (zelfde bron als de service).
        validate_facturatie_state(
            mode=FacturatieMode(mode),
            frequency=data.get("frequency") or "",
            next_date=data.get("next_invoice_date"),
            allows_on_account=account.allows_on_account,
            has_email=has_email,
        )
        return data


# ═══════════════════════════════════════════════════════════════════════════
# Shop/backoffice forms — Forms-migratie Tier 2.4
# ═══════════════════════════════════════════════════════════════════════════


class ShopLoginForm(TenantForm):
    """Login form voor webshop-klanten.

    turnstile_token en next zijn required=False: turnstile validatie
    gebeurt via externe API in de view, next redirect validatie via
    url_has_allowed_host_and_scheme in de view (conform CLAUDE.md
    "Redirects valideren").
    """

    turnstile_token = forms.CharField(required=False)
    email = forms.CharField(max_length=255)
    password = forms.CharField()
    next = forms.CharField(required=False)


class ShopProfileForm(TenantForm):
    """Mijn gegevens form (klant-zijde).

    Alle velden required=False: klant kan deels invullen. B2B-conditional
    velden (company_name, vat_id, kvk_number) worden altijd geaccepteerd
    door de form, de view past ze alleen toe als is_business=True.

    max_length waarden komen uit het Customer/Address model. Verbetering
    t.o.v. oude code: die deed [:N] truncatie per veld, nu valideert de
    form op max_length (fail-closed ipv silent truncation).
    """

    name = forms.CharField(max_length=200, required=False)
    phone = forms.CharField(max_length=50, required=False)
    company_name = forms.CharField(max_length=255, required=False)
    vat_id = forms.CharField(max_length=50, required=False)
    kvk_number = forms.CharField(max_length=20, required=False)
    billing_address_1 = forms.CharField(max_length=255, required=False)
    billing_postcode = forms.CharField(max_length=32, required=False)
    billing_city = forms.CharField(max_length=255, required=False)
    shipping_address_1 = forms.CharField(max_length=255, required=False)
    shipping_postcode = forms.CharField(max_length=32, required=False)
    shipping_city = forms.CharField(max_length=255, required=False)


class ShopPasswordForgotForm(TenantForm):
    email = StrictEmailField(max_length=255)


class StaffPasswordForgotForm(TenantForm):
    """Aanvraag "wachtwoord vergeten" van een medewerker: alleen een e-mailadres.

    Zelfde veldtype als `ShopPasswordForgotForm`. `turnstile_token` is hier niet
    verplicht: de view toetst het bij Cloudflare, zoals `shop_auth` dat doet. Het
    Form zegt niets over of het adres bestaat; de view geeft altijd hetzelfde antwoord.
    """

    email = StrictEmailField(max_length=255)
    turnstile_token = forms.CharField(required=False)


class MagicLinkRequestForm(TenantForm):
    """Aanvraag van een inloglink: alleen een e-mailadres.

    Spiegelt ShopPasswordForgotForm. De view geeft altijd dezelfde respons,
    ongeacht of het e-mailadres bestaat (geen account-enumeratie).
    """

    email = StrictEmailField(max_length=255)


class ShopPasswordSetForm(TenantForm):
    """Wachtwoord instellen na reset-link (shop + backoffice).

    Gebruikt door zowel shop_password_set als backoffice_password_set -
    de velden en validatie zijn identiek, het verschil zit in de view.

    required=False op beide velden zodat clean() de "Wachtwoorden komen
    niet overeen." foutmelding kan geven (exact het oude contract) in
    plaats van Django's standaard "Dit veld is verplicht."
    """

    new_password1 = forms.CharField(required=False)
    new_password2 = forms.CharField(required=False)

    def __init__(self, *args: Any, user: Any = None, **kwargs: Any) -> None:
        self.password_user = user
        super().__init__(*args, **kwargs)

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        p1 = data.get("new_password1", "")
        p2 = data.get("new_password2", "")
        if not p1 or p1 != p2:
            raise ValidationError(_("Wachtwoorden komen niet overeen."))
        validate_password(p1, self.password_user)
        return data


class SignupRequestForm(TenantForm):
    """Aanvraag van een account zonder bestelling: alleen een e-mailadres.

    turnstile_token is required=False omdat de verificatie via de externe API in
    de view gebeurt (zelfde patroon als ShopLoginForm). De view antwoordt in alle
    gevallen hetzelfde; deze form bewaakt alleen dat er een geldig adres binnenkomt.
    """

    email = StrictEmailField(max_length=255)
    turnstile_token = forms.CharField(required=False)


class SignupActivateForm(ShopPasswordSetForm):
    """Account activeren na de aanmeldlink: naam plus wachtwoord.

    Erft de twee wachtwoordvelden en validate_password van ShopPasswordSetForm.
    Het e-mailadres komt uit het token, niet uit dit formulier. Voornaam is
    verplicht (de klantnaam moet ergens vandaan komen), achternaam optioneel.
    """

    first_name = forms.CharField(
        max_length=100,
        error_messages={"required": gettext_lazy("Vul je voornaam in.")},
    )
    last_name = forms.CharField(max_length=100, required=False)
    # Optioneel: bij aanmelden zonder bestelling is een verplicht nummer een
    # drempel, en de klant kan het later aanvullen bij zijn gegevens.
    phone = forms.CharField(max_length=50, required=False)
    monthly_update = forms.BooleanField(required=False, initial=True)

    def clean_first_name(self) -> str:
        voornaam: str = self.cleaned_data["first_name"].strip()
        if not voornaam:
            raise ValidationError(_("Vul je voornaam in."))
        return voornaam


class WelcomeReminderForm(TenantForm):
    """Dagkeuze op het welkomstscherm: één weekdag, server-side gevalideerd.

    Het bestaande reminder-endpoint verwacht JSON uit de browser; dit scherm
    werkt met een gewone form-post zodat het ook zonder JavaScript werkt.
    """

    weekday = forms.ChoiceField(choices=[(str(i), str(i)) for i in range(7)])

    def clean_weekday(self) -> int:
        return int(self.cleaned_data["weekday"])


class UnsubscribeConfirmForm(forms.Form):
    """Bevestig-form voor de publieke afmeldpagina (POST). Token komt uit de URL.

    Alleen single-field validatie van `soort` (moet een bekende mailsoort zijn):
    de buitendeur die de service-mutatie afschermt (ADR-0002). Geen vrije velden.
    """

    soort = forms.ChoiceField(choices=[(k, k) for k in SOORT_LABELS])


class MagicLinkDoelForm(forms.Form):
    """Doel-whitelist voor de magic-link (`?doel=`).

    `required=False` ChoiceField: een afwezige of onbekende doel-waarde maakt het
    formulier ongeldig/leeg, waarna de view veilig terugvalt op shop-products.
    De choices zijn uitsluitend interne route-aliassen, dus geen open-redirect-risico
    (daarom is `url_has_allowed_host_and_scheme` hier niet nodig).
    """

    doel = forms.ChoiceField(choices=[("instellingen", "instellingen")], required=False)


# ═══════════════════════════════════════════════════════════════════════════
# Voornaam — medewerker stelt zijn eigen voornaam in (uniek per bakkerij)
# ═══════════════════════════════════════════════════════════════════════════


class VoornaamForm(TenantForm):
    """Buitendeur voor het instellen van de voornaam (`User.first_name`).

    Single-field `first_name`: trim + lengte + uniek-per-tenant. De uniciteit
    loopt via de gedeelde resolver `find_active_staff_by_voornaam` (exclude
    self), dezelfde bron als het service-vangnet en de login-backend - geen
    divergentie. Krijgt `tenant` (TenantForm) + `user` mee om het eigen record
    bij de uniciteit-check uit te sluiten.
    """

    first_name = forms.CharField(
        max_length=150,
        label=gettext_lazy("Voornaam"),
        error_messages={"required": gettext_lazy("Vul een voornaam in.")},
    )

    def __init__(self, *args: Any, user: Any = None, **kwargs: Any) -> None:
        self.voornaam_user = user
        super().__init__(*args, **kwargs)

    def clean_first_name(self) -> str:
        naam = (self.cleaned_data.get("first_name") or "").strip()
        if not naam:
            raise ValidationError(_("Vul een voornaam in."))
        if self.tenant is not None:
            bestaand = find_active_staff_by_voornaam(self.tenant, naam)
            eigen_pk = getattr(self.voornaam_user, "pk", None)
            if bestaand is not None and bestaand.user_id != eigen_pk:
                raise ValidationError(
                    _("Die voornaam is al in gebruik in deze bakkerij. Kies een andere.")
                )
        return naam


class TotpCodeForm(forms.Form):
    """Buitendeur voor de TOTP-code (6 cijfers) bij enrollment en verify.

    Single-field validatie: vorm (6 cijfers). De échte token-match gebeurt in de
    service-/view-laag tegen het ``TOTPDevice`` (twee lagen, ADR-0002).
    """

    code = forms.CharField(
        label=gettext_lazy("6-cijfercode"),
        min_length=6,
        max_length=6,
        strip=True,
        error_messages={
            "required": gettext_lazy("Voer de 6-cijfercode in."),
            "min_length": gettext_lazy("De code bestaat uit 6 cijfers."),
            "max_length": gettext_lazy("De code bestaat uit 6 cijfers."),
        },
    )
    # Alleen de verify-pagina rendert dit vinkje; bij enroll blijft het leeg.
    trust_device = forms.BooleanField(required=False)

    def clean_code(self) -> str:
        code = (self.cleaned_data.get("code") or "").strip()
        if not code.isdigit():
            raise ValidationError(_("De code bestaat uit 6 cijfers."))
        return code


class TotpRecoveryForm(forms.Form):
    """Buitendeur voor een TOTP-herstelcode (vorm ``xxxxxxxx-xxxxxxxx``).

    Vorm-validatie hier; de echte match tegen de gehashte codes gebeurt
    fail-closed in de service (``consume_code``).
    """

    code = forms.CharField(
        label=gettext_lazy("Herstelcode"),
        max_length=20,
        strip=True,
        error_messages={"required": gettext_lazy("Voer een herstelcode in.")},
    )

    def clean_code(self) -> str:
        code = (self.cleaned_data.get("code") or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{8}", code):
            raise ValidationError(_("Een herstelcode ziet eruit als 'a1b2c3d4-e5f6a7b8'."))
        return code
