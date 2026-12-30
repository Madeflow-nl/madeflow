"""Input voor de readonly cadeauquote: code of token plus de gewone mandregels."""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext
from rest_framework import serializers

from api.serializers.webshop_order import OrderLineInputSerializer
from gifts.services.quote import GIFT_INVALID, GiftCredential, gift_input_errors


class GiftQuoteSerializer(serializers.Serializer):  # type: ignore[misc]
    gift_code = serializers.CharField(required=False, allow_blank=True, default="", max_length=32)
    gift_token = serializers.CharField(required=False, allow_blank=True, default="", max_length=512)
    lines = OrderLineInputSerializer(many=True, required=False, default=list, max_length=50)
    fulfilment_type = serializers.ChoiceField(
        choices=["pickup", "delivery", "counter"], required=False, default="pickup"
    )
    pickup_location_id = serializers.IntegerField(required=False, allow_null=True, default=None)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        credential = GiftCredential(
            code=attrs["gift_code"].strip(), token=attrs["gift_token"].strip()
        )
        if not credential.present:
            raise serializers.ValidationError({"gift_code": gettext(GIFT_INVALID)})
        errors = gift_input_errors(
            credential, fulfilment_type=attrs["fulfilment_type"], recurring=False
        )
        if errors:
            raise serializers.ValidationError(errors)
        return attrs
