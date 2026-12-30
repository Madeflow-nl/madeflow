"""Buitendeur voor de cadeaubon aan de kassa: saldo opvragen en inwisselen op een rekening."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.utils.translation import gettext
from rest_framework import serializers


class CadeaubonSaldoSerializer(serializers.Serializer):  # type: ignore[misc]
    """De code zoals gescand of getikt; de service normaliseert en zoekt."""

    code = serializers.CharField(max_length=40, trim_whitespace=True)
    # Open tafel of balierekening: een bon voor één btw-tarief krijgt dan zijn maximum erbij.
    table_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    # Of een afhaalbestelling (Afhalen), voor hetzelfde maximum.
    order_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)


class CadeaubonInwisselenSerializer(serializers.Serializer):  # type: ignore[misc]
    """Een bon inwisselen op een tafel of balierekening, of op een afhaalbestelling.

    Precies één van ``table_id`` en ``order_id``; zonder bedrag zoveel als kan.
    """

    table_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    order_id = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    code = serializers.CharField(max_length=40, trim_whitespace=True)
    amount = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal("0.01"), required=False, allow_null=True
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if (attrs.get("table_id") is None) == (attrs.get("order_id") is None):
            raise serializers.ValidationError(gettext("Kies een rekening of een afhaalbestelling."))
        return attrs


class CadeaubonVerkochtSerializer(serializers.Serializer):  # type: ignore[misc]
    """De verkoop waarvan het scherm de verkochte bonnen wil tonen."""

    order_id = serializers.IntegerField(min_value=1)
