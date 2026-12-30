"""Buitendeur van factuur betalen aan de kassa."""

from __future__ import annotations

from decimal import Decimal

from rest_framework import serializers


class FactuurZoekSerializer(serializers.Serializer):  # type: ignore[misc]
    """De zoekterm (nummer, bedrijf, naam of e-mail)."""

    q = serializers.CharField(required=False, allow_blank=True, default="", max_length=100)


class FactuurBetalenSerializer(serializers.Serializer):  # type: ignore[misc]
    """Welke factuur, hoe, en welk bedrag (leeg: het hele openstaande bedrag)."""

    invoice_id = serializers.IntegerField(min_value=1)
    methode = serializers.ChoiceField(choices=("contant", "pin"))
    bedrag = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal("0.01"), required=False
    )
    idempotency_key = serializers.UUIDField()
