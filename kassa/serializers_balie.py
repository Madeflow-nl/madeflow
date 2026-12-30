"""Buitendeur van de balierekening (gesplitste toonbankverkoop)."""

from __future__ import annotations

from decimal import Decimal

from rest_framework import serializers

from core.email_fields import StrictEmailSerializerField
from kassa.serializers import _CheckoutLineSerializer, _ExtraBijOrderSerializer


class BalieOpenSerializer(_ExtraBijOrderSerializer):
    """Het mandje dat gesplitst wordt; zelfde vorm als afrekenen, zonder betaalwijze."""

    lines = _CheckoutLineSerializer(many=True, allow_empty=False)
    receipt_email = StrictEmailSerializerField(required=False, allow_blank=True, default="")
    idempotency_key = serializers.UUIDField()


class BalieTeruggeefSerializer(serializers.Serializer):  # type: ignore[misc]
    """Teruggeven: welke rekening, en het bedrag dat de kassier zag."""

    table_id = serializers.IntegerField(min_value=1)
    bedrag = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal("0"))
