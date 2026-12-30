"""Buitendeur voor de korting aan de kassa: soort plus getal, of de soort ``code`` plus de code.

Er is bewust geen bedrag-veld: de server rekent het bedrag altijd zelf
(``kassa.services.kassa_korting``). Een meegestuurd bedrag valt weg als onbekend veld.
De service herhaalt de checks fail-closed (ADR-0002).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from rest_framework import serializers

from core.email_fields import StrictEmailSerializerField
from kassa.services.kassa_korting import (
    KORTING_CODE,
    KORTING_CODE_LEEG,
    KORTING_NIET_NUL,
    KORTING_PCT,
    KORTING_PCT_MAX,
    SOORTEN,
    KassaKorting,
)


class KassaKortingSerializer(serializers.Serializer):  # type: ignore[misc]
    """``{"soort": "eur"|"pct", "waarde": "5.00"}`` of ``{"soort": "code", "code": ..., "email": ...}``."""

    soort = serializers.ChoiceField(choices=list(SOORTEN))
    waarde = serializers.DecimalField(
        max_digits=8, decimal_places=2, required=False, allow_null=True, default=None
    )
    code = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    email = StrictEmailSerializerField(required=False, allow_blank=True, default="")

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs["soort"] == KORTING_CODE:
            if not attrs["code"].strip():
                raise serializers.ValidationError({"code": KORTING_CODE_LEEG})
            return attrs
        waarde: Decimal | None = attrs["waarde"]
        if waarde is None or waarde <= 0:
            raise serializers.ValidationError({"waarde": KORTING_NIET_NUL})
        if attrs["soort"] == KORTING_PCT and waarde > 100:
            raise serializers.ValidationError({"waarde": KORTING_PCT_MAX})
        return attrs


def kassa_korting_uit(data: dict[str, Any] | None) -> KassaKorting | None:
    """Gevalideerde serializerdata naar de service-vorm; ``None`` = geen korting."""
    if not data:
        return None
    return KassaKorting(
        soort=data["soort"],
        waarde=data.get("waarde"),
        code=data.get("code", ""),
        email=data.get("email", ""),
    )


class KassaQuoteSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor de kassa-quote: code, het mandje, betaalmethode en optioneel e-mail."""

    code = serializers.CharField(max_length=64, allow_blank=False)
    lines = serializers.ListField(child=serializers.DictField(), allow_empty=True, max_length=200)
    payment_method = serializers.ChoiceField(
        choices=["contant", "pin", "mollie", "bitcoin", "cod"], required=False, default="contant"
    )
    email = StrictEmailSerializerField(required=False, allow_blank=True, default="")
    # Rekenen zoals de server straks: prijscategorie van het mandje en (Bestelling) de klant.
    price_category = serializers.SlugField(max_length=64, required=False, default="retail")
    customer_id = serializers.IntegerField(
        min_value=1, required=False, allow_null=True, default=None
    )

    def validate_lines(self, value: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Elke regel met dezelfde buitendeur als afrekenen (product OF vrij bedrag)."""
        from kassa.serializers import _CheckoutLineSerializer

        regels = _CheckoutLineSerializer(data=value, many=True)
        regels.is_valid(raise_exception=True)
        return list(regels.validated_data)


class PickupKortingSerializer(serializers.Serializer):  # type: ignore[misc]
    """Korting op een bestaande afhaal-order: welke order en welke korting (verplicht)."""

    order_id = serializers.IntegerField(min_value=1)
    korting = KassaKortingSerializer()
