"""Het formulier Nieuwe bestelling (toonbank en telefoon) en de nieuwe klant erbij.

Verhuisd uit ``orders/forms.py`` om die module onder de backstop te houden; het
gedrag is ongewijzigd. ``orders.forms`` her-exporteert beide klassen, dus
bestaande imports blijven werken.
"""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from typing import Any, cast

from django import forms
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from core.constants import GIFT_VOUCHER_METHOD, MAX_QUANTITY_PER_LINE, TERMINAL_PAYMENT_METHODS
from core.email_fields import StrictEmailField
from core.forms import TenantForm
from customers.models import Customer
from customers.services import customer_with_email_exists
from orders.models import Order, PickupLocation

#: Klanttype voor een bestelling van de bakker zelf voor een eigen verkooppunt.
INTERN = "intern"


class OrderCreateForm(TenantForm):
    """Hoofdform voor backoffice order creation (toonbank/telefoon).

    Cross-field validatie (pickup_date verplicht bij pickup, etc.) blijft in
    de view omdat foutmeldingen als messages.error() worden getoond.
    """

    fulfilment_type = forms.ChoiceField(choices=Order.FULFILMENT_CHOICES)
    customer_type = forms.ChoiceField(
        choices=[("existing", "Existing"), ("new", "New"), (INTERN, "Intern")],
    )
    # Bij ``customer_type=intern``: het eigen verkooppunt waarvoor de bakker
    # bestelt. De queryset (deze bakkerij, actief, eigen punt) zet ``__init__``;
    # een punt van een andere bakkerij of een gewone locatie is een formulierfout.
    eigen_verkooppunt = forms.ModelChoiceField(
        queryset=PickupLocation.objects.none(), required=False
    )
    existing_customer = forms.IntegerField(required=False)
    order_lines_json = forms.CharField(required=False)
    pickup_date = forms.DateField(required=False)
    delivery_date = forms.DateField(required=False)
    pickup_location = forms.IntegerField(required=False)
    # "bitcoin" is webshop-checkout-only (PLAN_BITCOIN_BETAALMETHODE, buiten
    # scope v1 voor de backoffice): hier aan de buitendeur weigeren, zodat een
    # crafted POST geen bitcoin-order zonder betaalflow kan aanmaken.
    # Hetzelfde geldt voor de betaalwijze van een pinterminal-aanbieder ("ccv"): die
    # ontstaat alleen via de kassa met een terminal, nooit via dit formulier.
    # En voor "cadeaubon": die ontstaat alleen door een bon met code in te wisselen.
    # Niet verplicht op veldniveau: een interne bestelling negeert de betaalwijze.
    # Voor elke klantbestelling eist ``clean`` hem alsnog, met de gewone melding.
    payment_method = forms.ChoiceField(
        required=False,
        choices=[
            c
            for c in Order.PAYMENT_METHOD_CHOICES
            if c[0] not in ("bitcoin", GIFT_VOUCHER_METHOD) and c[0] not in TERMINAL_PAYMENT_METHODS
        ],
    )
    notes = forms.CharField(required=False)
    # Betaalverzoek-optie: klant wil een factuur (COMMIT_6 bedraadt de trigger;
    # COMMIT_4 legt de wens vast op de order).
    wants_invoice = forms.BooleanField(required=False)
    # Echo-only snapshot van de Alpine-state (winkelwagen + klant + scalars) om
    # het formulier bij een aanmaak-fout te herstellen. Niet gebruikt door
    # create_order(); puur voor re-display via json_script. Daarom geen validatie.
    pos_restore_state = forms.CharField(required=False)
    # Bewuste keuze van de balie om boven de productie-cap door te zetten (de
    # tweede POST, na de "Toch doorzetten"-modal). Alleen deze backoffice-form
    # kent het veld; de webshop-checkout houdt de harde muur. Afwezig = False,
    # dus fail-closed.
    allow_capacity_override = forms.BooleanField(required=False)
    # Bewuste keuze van de balie om deze bestelling stil in te voeren: geen
    # bevestigingsmail naar de klant (bijv. een levering die al geweest is en
    # alleen nog administratief geboekt wordt). Afwezig = False = wel mailen,
    # zodat een oudere client of een crafted POST de mail nooit stilzet.
    suppress_confirmation_email = forms.BooleanField(required=False)

    #: Absoluut plafond voor een persoonlijke tekst aan de buitendeur. Geen
    #: per-product-cap (de Form heeft geen product-context) — die exacte cap
    #: doet de service (`apply_custom_text`). Dit weert alleen absurd lange
    #: invoer voordat 'ie de service bereikt.
    CUSTOM_TEXT_CEILING = 500

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if self.tenant is not None:
            punt_veld = cast(forms.ModelChoiceField, self.fields["eigen_verkooppunt"])  # type: ignore[type-arg]
            punt_veld.queryset = PickupLocation.objects.for_tenant(self.tenant).filter(
                is_active=True, is_eigen_verkooppunt=True
            )

    def clean_order_lines_json(self) -> str:
        """Valideer regeltypen vóór parsing; productregels blijven in de service."""
        value = self.cleaned_data.get("order_lines_json", "")
        if not value:
            return str(value)
        try:
            data = json.loads(value)
        except json.JSONDecodeError:
            raise forms.ValidationError(_("Ongeldig JSON formaat.")) from None
        if not isinstance(data, list):
            raise forms.ValidationError(_("Verwacht een JSON array."))
        for line in data:
            self._validate_order_line(line)
        return str(value)

    @staticmethod
    def _valid_line_id(value: Any) -> bool:
        """IDs mogen ook numerieke tekst zijn; nooit booleans of fracties."""
        if isinstance(value, str):
            if not value.isascii() or not value.isdecimal() or len(value) > 19:
                return False
            value = int(value)
        return type(value) is int and 0 < value <= 2**63 - 1

    def _validate_order_line(self, line: Any) -> None:
        if not isinstance(line, dict):
            raise forms.ValidationError(_("Elke orderregel moet een JSON object zijn."))
        is_free = line.get("free_amount") is not None
        quantity = line.get("quantity", 1 if is_free else 0)
        if type(quantity) is not int or not 1 <= quantity <= MAX_QUANTITY_PER_LINE:
            raise forms.ValidationError(
                _("Aantal moet een geheel getal van 1 tot %(max)s zijn.")
                % {"max": MAX_QUANTITY_PER_LINE}
            )
        for key in ("product_id", "preset_id", "vat_category_id"):
            value = line.get(key)
            if value is not None and value != "" and not self._valid_line_id(value):
                raise forms.ValidationError(_("Ongeldige product- of tariefkeuze."))
        if not is_free and not self._valid_line_id(line.get("product_id")):
            raise forms.ValidationError(_("Selecteer een geldig product."))
        options = line.get("selected_option_ids", [])
        if not isinstance(options, list) or any(
            type(option) is not int or not self._valid_line_id(option) for option in options
        ):
            raise forms.ValidationError(_("Optiekeuzes moeten een lijst van geldige IDs zijn."))
        self._validate_line_text(line)
        if is_free:
            self._validate_line_amount(line["free_amount"])

    def _validate_line_text(self, line: dict[str, Any]) -> None:
        text = line.get("custom_text")
        if text is not None and not isinstance(text, str):
            raise forms.ValidationError(_("Persoonlijke tekst moet tekst zijn."))
        if text and len(text) > self.CUSTOM_TEXT_CEILING:
            raise forms.ValidationError(
                _("Persoonlijke tekst is te lang (max %(max)s tekens).")
                % {"max": self.CUSTOM_TEXT_CEILING}
            )
        if not isinstance(line.get("description", ""), str):
            raise forms.ValidationError(_("Omschrijving moet tekst zijn."))

    @staticmethod
    def _validate_line_amount(value: Any) -> None:
        if type(value) not in (str, int, float):
            raise forms.ValidationError(_("Bedrag moet een positief eindig getal zijn."))
        try:
            amount = Decimal(str(value))
        except InvalidOperation:
            raise forms.ValidationError(_("Ongeldig bedrag.")) from None
        if not amount.is_finite() or amount <= 0:
            raise forms.ValidationError(_("Bedrag moet een positief eindig getal zijn."))

    def clean(self) -> dict[str, Any]:
        """Voordeur-validatie voor de betaalverzoek-keuze (mollie).

        Twee lagen (ADR-0002): hier de nette 400, de service
        (``create_order_payment_link``) blijft het fail-closed vangnet. De
        overige methoden (cod/on_account/not_paid) houden hun bestaande contract.
        """
        cleaned = super().clean() or {}
        if cleaned.get("customer_type") == INTERN:
            self._validate_intern(cleaned)
            return cleaned
        if not cleaned.get("payment_method") and "payment_method" not in self.errors:
            self.add_error(
                "payment_method", self.fields["payment_method"].error_messages["required"]
            )
        if cleaned.get("payment_method") == "mollie":
            self._validate_betaalverzoek(cleaned)
        return cleaned

    def _validate_intern(self, cleaned: dict[str, Any]) -> None:
        """Een interne bestelling heeft een eigen verkooppunt en een dag nodig.

        Betaalwijze, factuurwens en klant uit de POST tellen niet: de service
        (``maak_interne_bestelling``) kiest zelf de systeemklant, cod en prijs 0.
        """
        if cleaned.get("eigen_verkooppunt") is None and "eigen_verkooppunt" not in self.errors:
            self.add_error("eigen_verkooppunt", _("Kies een eigen verkooppunt."))
        if cleaned.get("pickup_date") is None and "pickup_date" not in self.errors:
            self.add_error("pickup_date", _("Kies de dag waarvoor je bakt."))

    def _validate_betaalverzoek(self, cleaned: dict[str, Any]) -> None:
        """Betaalverzoek vereist een Mollie-koppeling en een klant-e-mailadres."""
        if self.tenant is None or not (getattr(self.tenant, "mollie_api_key", "") or ""):
            raise forms.ValidationError(
                _("Betaalverzoek kan niet: deze bakkerij heeft geen Mollie-koppeling.")
            )
        # Nieuwe klant: e-mail is al verplicht via NewCustomerForm. Bestaande
        # klant: een klant MOET geselecteerd zijn (anders valt de view terug op de
        # e-mailloze counter/systeemklant en gaat er wel een link maar geen mail
        # uit), en die klant moet een e-mailadres hebben.
        if cleaned.get("customer_type") == "existing":
            customer_id = cleaned.get("existing_customer")
            customer = (
                Customer.objects.for_tenant(self.tenant).filter(pk=customer_id).first()
                if customer_id
                else None
            )
            if customer is None:
                raise forms.ValidationError(
                    _("Selecteer een klant met e-mailadres voor een betaalverzoek.")
                )
            if not (customer.email or ""):
                raise forms.ValidationError(
                    _(
                        "Deze klant heeft geen e-mailadres; "
                        "een betaalverzoek kan niet verstuurd worden."
                    )
                )


class NewCustomerForm(TenantForm):
    """Form voor nieuwe klant aanmaken bij backoffice order creation."""

    new_customer_name = forms.CharField(
        error_messages={"required": gettext_lazy("Vul een naam in voor de nieuwe klant.")},
    )
    new_customer_email = StrictEmailField(
        error_messages={
            "required": gettext_lazy("Vul een e-mailadres in voor de nieuwe klant."),
            "invalid": gettext_lazy("Vul een geldig e-mailadres in."),
        },
    )
    new_customer_phone = forms.CharField(required=False)

    def clean_new_customer_email(self) -> str:
        """Weiger aan de voordeur een e-mail die al bij een klant hoort.

        De service (`create_customer`) is het fail-closed vangnet voor de race;
        deze check geeft de bakker meteen een nette melding in plaats van een 500.
        """
        email = str(self.cleaned_data["new_customer_email"]).strip()
        if self.tenant is not None and customer_with_email_exists(self.tenant, email):
            raise forms.ValidationError(
                _("Er bestaat al een klant met dit e-mailadres. Kies Bestaande klant.")
            )
        return email
