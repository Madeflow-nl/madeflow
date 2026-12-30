"""
Validators for order models.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from core.constants import VALID_PAYMENT_METHOD_CODES


def validate_payment_method_codes(value: list[str]) -> None:
    """
    Validate that every item in the list is a valid payment method code.

    Raises ValidationError for any unrecognized code.
    """
    if not isinstance(value, list):
        raise ValidationError(gettext("Betaalmethodes moeten een lijst zijn."))
    invalid = [code for code in value if code not in VALID_PAYMENT_METHOD_CODES]
    if invalid:
        raise ValidationError(
            gettext("Ongeldige betaalmethode-codes: %(codes)s. Geldige codes: %(geldig)s")
            % {
                "codes": ", ".join(invalid),
                "geldig": ", ".join(sorted(VALID_PAYMENT_METHOD_CODES)),
            }
        )
