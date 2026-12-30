"""Buitendeur voor "Factuur sturen" in de kassa-Geschiedenis (ADR-0002)."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from core.constants import ORDER_STATUS_COMPLETED
from core.email_fields import StrictEmailSerializerField
from orders.models import Order


class FactuurSturenSerializer(serializers.Serializer):  # type: ignore[misc]
    """Afgeronde order van deze tenant; e-mail en naam verplicht voor een nieuwe factuur.

    Een order die al een factuur heeft wordt alleen opnieuw verstuurd; dan zijn de
    gegevensvelden niet nodig. Dezelfde regels staan fail-closed in
    ``kassa.services.factuur``.
    """

    order_id = serializers.IntegerField(min_value=1)
    email = StrictEmailSerializerField(required=False, allow_blank=True, max_length=254)
    naam = serializers.CharField(required=False, allow_blank=True, max_length=255)
    adres = serializers.CharField(required=False, allow_blank=True, max_length=255)
    postcode = serializers.CharField(required=False, allow_blank=True, max_length=20)
    plaats = serializers.CharField(required=False, allow_blank=True, max_length=100)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        tenant = self.context["request"].tenant
        order = (
            Order.objects.for_tenant(tenant)
            .filter(
                pk=attrs["order_id"],
                status=ORDER_STATUS_COMPLETED,
                is_split_parent=False,
                paid_via_split_parent=False,
            )
            .only("pk", "invoice_id")
            .first()
        )
        if order is None:
            raise serializers.ValidationError({"order_id": "Geen afgeronde bestelling."})
        if order.invoice_id is None:
            if not (attrs.get("email") or "").strip():
                raise serializers.ValidationError({"email": "Vul een e-mailadres in."})
            if not (attrs.get("naam") or "").strip():
                raise serializers.ValidationError({"naam": "Vul een naam of bedrijf in."})
        return attrs
