"""Forms voor de kassa: publieke bedankpagina + pincode-login."""

from __future__ import annotations

from datetime import date as date_cls
from datetime import timedelta
from decimal import Decimal
from typing import Any

from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.models import User
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy, ngettext

from core.email_fields import StrictEmailField
from core.forms import BedragField, TenantForm
from core.models import TenantStaff
from kassa.models import KassaSettings
from kassa.services.dagafsluiten import DagafsluitRegel
from kassa.services.pin_auth import pin_collision
from orders.models import FreeLinePreset
from products.models import VatCategory


class ReceiptEmailForm(TenantForm):
    """E-mailadres voor de bon-per-e-mail op de bedankpagina."""

    email = StrictEmailField(
        error_messages={
            "required": gettext_lazy("Vul een geldig e-mailadres in."),
            "invalid": gettext_lazy("Vul een geldig e-mailadres in."),
        }
    )


class PinSetForm(TenantForm):
    """Buitendeur voor het (her)instellen van een 6-cijferige pincode.

    Single-field formaat (precies 6 cijfers) + cross-field (pin == herhaling) +
    de business-regel uniek-per-tenant (gedeeld met `set_pin` via `pin_collision`).
    De `staff` wordt meegegeven zodat de eigen pincode niet als botsing met
    zichzelf telt bij een wijziging.
    """

    pin = forms.CharField(
        label="Pincode",
        error_messages={"required": gettext_lazy("Vul een pincode van 6 cijfers in.")},
    )
    pin_herhaling = forms.CharField(
        label="Herhaal pincode",
        error_messages={"required": gettext_lazy("Herhaal de pincode.")},
    )

    def __init__(self, *args: Any, staff: Any = None, **kwargs: Any) -> None:
        self.staff = staff
        super().__init__(*args, **kwargs)

    def clean_pin(self) -> str:
        pin = str(self.cleaned_data["pin"])
        if not (len(pin) == 6 and pin.isdigit()):
            raise forms.ValidationError(gettext_lazy("De pincode moet precies 6 cijfers zijn."))
        return pin

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        pin = cleaned.get("pin")
        herhaling = cleaned.get("pin_herhaling")
        if pin and herhaling and pin != herhaling:
            self.add_error("pin_herhaling", gettext_lazy("De pincodes zijn niet gelijk."))
            return cleaned
        if pin and self.tenant is not None:
            exclude_pk = self.staff.pk if self.staff is not None else None
            if pin_collision(self.tenant, pin, exclude_staff_pk=exclude_pk):
                self.add_error(
                    "pin",
                    gettext_lazy(
                        "Deze pincode is al in gebruik binnen je bakkerij. Kies een andere."
                    ),
                )
        return cleaned


class PinUnlockForm(TenantForm):
    """Buitendeur voor het ontgrendelen met een pincode.

    Alleen single-field formaat (precies 6 cijfers) hier; de device-gate, de
    lockout en de staff-resolutie zitten in `verify_pin` (de service).
    """

    pin = forms.CharField(
        label="Pincode",
        error_messages={"required": "Vul je pincode van 6 cijfers in."},
    )

    # "Wie ben je?" (K5b): de gekozen tegel; leeg = de pincode zoekt zelf de medewerker.
    staff_id = forms.IntegerField(required=False, min_value=1)

    def clean_pin(self) -> str:
        pin = str(self.cleaned_data["pin"])
        if not (len(pin) == 6 and pin.isdigit()):
            raise forms.ValidationError(gettext_lazy("De pincode moet precies 6 cijfers zijn."))
        return pin


class WieForm(forms.Form):
    """De gekozen tegel op "Wie ben je?" (querystring ``?wie=<id>``); de view toetst hem tegen de tegels."""

    wie = forms.IntegerField(min_value=1)


class RememberMeAuthenticationForm(AuthenticationForm):
    """Volledige kassa-login met een 'onthoud mij op dit apparaat'-vinkje.

    Het vinkje stuurt of de sessie lang blijft (90 dagen) en het apparaat
    vertrouwd wordt (device-enroll). De afhandeling zit in de view; deze form
    voegt alleen het veld toe. De gedeelde backoffice-login blijft ongemoeid.
    """

    remember_me = forms.BooleanField(
        label="Onthoud mij op dit apparaat",
        required=False,
    )

    def confirm_login_allowed(self, user: User) -> None:
        """Alleen actieve medewerkers van deze bakkerij loggen in op de kassa.

        De ``User`` is globaal over bakkerijen; zonder deze check kon een
        webshopklant zich op elke kassa als vertrouwd apparaat laten onthouden
        (BakteamROOD okt 2026, BTR-2026-0003). Ook een platform-superuser zonder
        medewerkersrol hier niet: de kassa vraagt geen 2FA, dus anders kwam een
        wachtwoord alleen al in de kassa van elke bakkerij (besluit 22 okt).
        """
        super().confirm_login_allowed(user)
        tenant = getattr(self.request, "tenant", None)
        is_staff_here = (
            tenant is not None
            and TenantStaff.objects.filter(tenant=tenant, user=user, is_active=True).exists()
        )
        if not is_staff_here:
            raise forms.ValidationError(
                gettext_lazy(
                    "Dit account hoort niet bij de kassa van deze bakkerij. "
                    "Log in met je medewerkersaccount."
                ),
                code="not_staff",
            )


class KassaSettingsForm(TenantForm):
    """Backoffice-instelling: vergrendelen, los-bedrag-rem en kasverschil-meldgrens.

    Vier KassaSettings-velden (eigenaar-gated via de settings-router). De
    auto-lock-tijd is een vaste keuze (Uit/5/10/15 min) zodat negatieve of
    rare waarden niet eens kunnen; de view bewaart de waarden.

    De meldgrens hoort hier en niet bij de bedrijfsgegevens: hij staat naast
    `max_free_amount` omdat het allebei euro-remmen op de kassa zijn, en de
    bakker zoekt hem onder Kassa. Een negatieve grens wordt geweigerd; leeg valt
    terug op de model-default (zie `cleaned_meldgrens`), zodat er precies een
    bron van waarheid is voor dat getal.
    """

    AUTO_LOCK_CHOICES = [
        ("0", "Uit"),
        ("5", "5 minuten"),
        ("10", "10 minuten"),
        ("15", "15 minuten"),
    ]

    auto_lock_after_minutes = forms.TypedChoiceField(
        choices=AUTO_LOCK_CHOICES,
        coerce=int,
        label="Kassa automatisch vergrendelen na",
    )
    lock_after_each_sale = forms.BooleanField(
        required=False,
        label="Na elke verkoop vergrendelen",
    )
    max_free_amount = BedragField(
        required=False,
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.01"),
        label="Maximaal los bedrag aan de kassa",
        help_text="Leeg = de standaard van € 250,00.",
    )
    kassatelling_meldgrens = BedragField(
        required=False,
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0"),
        label="Meld een kasverschil vanaf",
        help_text="Leeg = terug naar de standaard van € 10,00.",
        error_messages={"min_value": gettext_lazy("Kan niet negatief zijn.")},
    )

    def cleaned_meldgrens(self) -> Decimal:
        """De meldgrens; een leeg veld valt terug op de model-default, niet op nul.

        Nul zou betekenen dat elk verschil boven nul een reden eist, en dat is een
        heel andere instelling dan "ik heb niets ingevuld".
        """
        waarde = self.cleaned_data.get("kassatelling_meldgrens")
        if waarde is not None:
            return Decimal(waarde)
        standaard: Decimal = KassaSettings._meta.get_field("kassatelling_meldgrens").get_default()
        return standaard


class FreeLinePresetForm(forms.ModelForm):  # type: ignore[type-arg]
    """Beheer van een vrije-verkoop preset (Diversen-knop): naam + BTW + grootboek.

    De `vat_category`-keuzelijst is tenant-gescoped (buitendeur, fail-closed): een
    BTW-categorie van een andere bakkerij zit niet in de choices en wordt geweigerd.
    Het model-`clean()` herhaalt die check (tweede laag). De grootboek-code is vrije
    tekst; de mapping-check is fail-closed in de service (de mapping kan bij
    aanmaken nog ontbreken).
    """

    class Meta:
        model = FreeLinePreset
        fields = ["name", "vat_category", "ledger_category", "sort_order", "is_active"]
        labels = {
            "name": "Naam",
            "vat_category": "BTW-tarief",
            "ledger_category": "Grootboekrekening",
            "sort_order": "Volgorde",
            "is_active": "Actief",
        }
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-input", "placeholder": "Diversen 9%"}),
            "ledger_category": forms.TextInput(
                attrs={"class": "form-input", "placeholder": "8001"}
            ),
            "sort_order": forms.NumberInput(attrs={"class": "form-input", "min": 0}),
        }

    def __init__(self, *args: Any, tenant: Any = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if tenant is not None:
            self.fields["vat_category"].queryset = VatCategory.objects.for_tenant(  # type: ignore[attr-defined]
                tenant
            )
        self.fields["vat_category"].widget.attrs["class"] = "form-input"
        self.fields["ledger_category"].help_text = (
            "Grootboek-code voor je boekhouding (bijv. 8001). Moet bestaan in je "
            "boekhoud-grootboek; de dagomzet-push controleert dat fail-closed."
        )


#: Hoe ver terug je het dagafsluiten nog mag invullen (derving die je vergeten was).
DAGAFSLUIT_TERUGBLIK_DAGEN = 7


class DagafsluitDatumForm(forms.Form):
    """Buitendeur voor de vraag *welke dag* je afsluit: vandaag of tot 7 dagen terug.

    Leeg veld = vandaag (de kale pagina). Fail-closed op het venster: een dag in de
    toekomst of ouder dan ``DAGAFSLUIT_TERUGBLIK_DAGEN`` wordt geweigerd, zodat je
    derving nooit per ongeluk op een verkeerde dag boekt. `clean_datum` levert altijd
    een datum op, zodat de view geen None-geval hoeft af te vangen.
    """

    datum = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        error_messages={"invalid": gettext_lazy("Ongeldige datum.")},
    )

    def clean_datum(self) -> date_cls:
        """Val terug op vandaag; weiger de toekomst en alles buiten het terugblik-venster."""
        vandaag = timezone.localdate()
        dag = self.cleaned_data.get("datum") or vandaag
        if dag > vandaag:
            raise forms.ValidationError(gettext("Je kunt geen dag in de toekomst afsluiten."))
        if dag < vandaag - timedelta(days=DAGAFSLUIT_TERUGBLIK_DAGEN):
            raise forms.ValidationError(
                ngettext(
                    "Je kunt tot %(n)s dag terug afsluiten.",
                    "Je kunt tot %(n)s dagen terug afsluiten.",
                    DAGAFSLUIT_TERUGBLIK_DAGEN,
                )
                % {"n": DAGAFSLUIT_TERUGBLIK_DAGEN}
            )
        return dag


class DagafsluitenForm(forms.Form):
    """Buitendeur voor het dagafsluiten: per relevant product een over-aantal (>= 0).

    De velden zijn dynamisch (`over_<product_id>`), gebouwd uit de vandaag relevante
    producten, zodat de form nooit een product buiten die set accepteert. Leeg veld =
    0 over. `cleaned_overs` levert het `{product_id: aantal}`-beeld voor de service.
    Het vinkje `is_uitschieter` markeert de dag als eenmalige uitschieter (A5): de
    voorspeller leert er dan niet van.
    """

    is_uitschieter = forms.BooleanField(
        required=False,
        label=gettext_lazy("Deze dag was een uitschieter (niet meeleren in de voorspelling)"),
    )

    def __init__(
        self, *args: Any, regels: list[DagafsluitRegel] | None = None, **kwargs: Any
    ) -> None:
        super().__init__(*args, **kwargs)
        self._regels = regels or []
        for regel in self._regels:
            self.fields[f"over_{regel.product.pk}"] = forms.IntegerField(
                min_value=0,
                required=False,
                initial=regel.aantal_over,
                label=regel.product.name,
                error_messages={
                    "min_value": gettext_lazy("Kan niet negatief zijn."),
                    "invalid": gettext_lazy("Vul een heel getal in."),
                },
            )

    def rijen(self) -> list[tuple[DagafsluitRegel, forms.BoundField]]:
        """Koppel elke productregel aan zijn bound veld, voor de template-render."""
        return [(regel, self[f"over_{regel.product.pk}"]) for regel in self._regels]

    def cleaned_overs(self) -> dict[int, int]:
        """`{product_id: aantal_over}` uit de schoongemaakte velden (leeg veld = 0)."""
        overs: dict[int, int] = {}
        for regel in self._regels:
            waarde = self.cleaned_data.get(f"over_{regel.product.pk}")
            overs[regel.product.pk] = waarde if waarde is not None else 0
        return overs


class FreeLinePresetActionForm(TenantForm):
    """Buitendeur voor preset-acties die alleen een id nodig hebben (verwijderen)."""

    preset_id = forms.IntegerField()


class RevokeDeviceForm(TenantForm):
    """Buitendeur voor het intrekken van een vertrouwd apparaat (de noodknop).

    Valideert tenant-gescoped dat het apparaat bestaat en nog actief is; een
    vreemd of al-ingetrokken id geeft een nette fout (geen state-change).
    """

    device_id = forms.IntegerField()

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        device_id = cleaned.get("device_id")
        if device_id is None or self.tenant is None:
            return cleaned

        from kassa.models import KassaTrustedDevice

        device = (
            KassaTrustedDevice.objects.for_tenant(self.tenant)
            .filter(pk=device_id, revoked_at__isnull=True)
            .first()
        )
        if device is None:
            raise forms.ValidationError(gettext("Apparaat niet gevonden."))
        self.device = device
        return cleaned


class DagrapportForm(forms.Form):
    """Welke kassadag het dagrapport toont (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT); leeg = vandaag."""

    dag = forms.DateField(required=False)
