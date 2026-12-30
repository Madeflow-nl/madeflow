"""Serializers voor orders-endpoints (ADR-0002: input via serializer).

`AddOrderLineSerializer` is de gedeelde buitendeur voor het toevoegen van een
regel aan een BESTAANDE order: backoffice order-detail (`api_add_order_line`) en
het kassa-afhaal-bewerken (de bulk-update). Spiegelt de kassa-
`_CheckoutLineSerializer`; bewust in `orders` zodat de kassa hem importeert
(geen orders->kassa-koppeling).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from rest_framework import serializers


class AddOrderLineSerializer(serializers.Serializer):  # type: ignore[misc]
    """Eén toe-te-voegen orderregel: OF een productregel (`product_id`) OF een vrije
    regel (`free_amount` + een tarief-bron, `preset_id` of `vat_category_id`).

    De XOR + de eis dat een vrije regel een tarief-bron heeft, zijn de nette-400
    buitendeur; de business-rule (tarief server-side, bedrag > 0, tenant-eigen)
    blijft fail-closed in `create_free_line` (ADR-0002 regel 2).
    """

    product_id = serializers.IntegerField(min_value=1, required=False)
    quantity = serializers.IntegerField(min_value=1, required=False, default=1)
    selected_option_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1), required=False, default=list
    )
    free_amount = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal("0.01"), required=False
    )
    preset_id = serializers.IntegerField(min_value=1, required=False)
    vat_category_id = serializers.IntegerField(min_value=1, required=False)
    description = serializers.CharField(
        max_length=200, required=False, allow_blank=True, default=""
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """XOR: productregel OF vrije regel; een vrije regel heeft een tarief-bron."""
        is_product = attrs.get("product_id") is not None
        is_free = attrs.get("free_amount") is not None
        if is_product == is_free:
            raise serializers.ValidationError(
                "Een regel is OF een product OF een vrij bedrag, niet beide."
            )
        if is_free and attrs.get("preset_id") is None and attrs.get("vat_category_id") is None:
            raise serializers.ValidationError(
                "Een vrije regel vereist een preset of een BTW-categorie."
            )
        return attrs
