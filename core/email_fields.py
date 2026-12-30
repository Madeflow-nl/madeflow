"""E-mailvelden die adressen met een vreemd teken in het domein weigeren.

Django's standaard ``EmailField`` accepteert internationale domeinen (IDN): een
domein met een letter als ``ļ`` of ``ü`` of de punycode-vorm daarvan
(``xn--...``). Browsers zetten zo'n domein in een ``<input type="email">`` zelf
om naar punycode, dus ``outlook.comļ`` komt binnen als ``outlook.xn--com-uva``
en wordt opgeslagen. Elke mail naar dat adres faalt daarna stil.

Voor onze klanten is zo'n adres vrijwel altijd een tikfout, dus we weigeren het
aan de voordeur. Gebruik ``StrictEmailField`` (Django-form) of
``StrictEmailSerializerField`` (DRF) in plaats van de standaardvelden;
afgedwongen door ``core/tests_email_fields.py``.
"""

from __future__ import annotations

from typing import Any

from django import forms
from django.core.exceptions import ValidationError
from rest_framework import serializers

IDN_EMAIL_MESSAGE = "Er staat een teken in dat niet in een e-mailadres hoort, controleer het adres."


def validate_no_idn_domain(value: str) -> None:
    """Weiger een adres met een niet-ASCII-teken of punycode-label in het domein.

    Adressen zonder ``@`` laat deze validator met rust: die vangt de standaard
    e-mailvalidator al af, en zo krijgt de klant één melding en niet twee.
    """
    if not value or "@" not in value:
        return
    domain = value.rsplit("@", 1)[1]
    labels = domain.lower().split(".")
    if not domain.isascii() or any(label.startswith("xn--") for label in labels):
        # Eigen code, zodat een veld met een eigen "invalid"-tekst deze melding niet
        # overschrijft: "Vul een geldig e-mailadres in." zegt de klant niet wat er mis is.
        raise ValidationError(IDN_EMAIL_MESSAGE, code="idn")


class StrictEmailField(forms.EmailField):
    """Form-``EmailField`` die ook IDN/punycode-domeinen weigert."""

    default_validators = [*forms.EmailField.default_validators, validate_no_idn_domain]


class StrictEmailSerializerField(serializers.EmailField):  # type: ignore[misc]
    """Serializer-``EmailField`` die ook IDN/punycode-domeinen weigert."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.validators.append(validate_no_idn_domain)
